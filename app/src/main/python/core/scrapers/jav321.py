"""JAV321 爬蟲"""
import re
from typing import Optional

from core.logger import get_logger

logger = get_logger(__name__)
from urllib.parse import urljoin, urlsplit
from bs4 import BeautifulSoup
from .base import BaseScraper
from .errors import SourceBlocked, SourceUnreachable
from .models import Video, Actress
from .utils import (
    DEFAULT_HEADERS, get_html, leading_catalogue_number, post_html, rate_limit,
    same_catalogue_number, strip_number_prefix,
)
from core.source_probe import ProbePlan, ProbeTarget


def _matching_link(soup, number):
    for link in soup.select('.row a[href*="/video/"]'):
        target = urljoin('https://www.jav321.com', str(link.get('href')))
        parts = urlsplit(target)
        if parts.scheme != 'https' or parts.netloc != 'www.jav321.com':
            continue
        match = re.fullmatch(r'/video/([^/]+)/?', parts.path)
        if match and same_catalogue_number(number, match.group(1), padded=True):
            return target
    return None


def _declared_numbers(column):
    for label in column.select('b'):
        if label.get_text(strip=True).rstrip('：:') not in ('品番', '番号'):
            continue
        parts = []
        for node in label.next_siblings:
            if node.name in ('br', 'b'):
                break
            parts.append(node.get_text(strip=True) if node.name else str(node))
        yield ''.join(parts).strip(' :：\r\n\t')


def _force_https(url: str) -> str:
    """DMM 圖片回傳 http://；這裡統一升 https（DMM 圖床支援 https，避免混合內容）。
    圖片代理現在對公網 http 也放行，所以這已不是代理的硬性要求，函式保留只為輸出一致。"""
    if url and url.startswith('http://'):
        return 'https://' + url[len('http://'):]
    return url


def _find_next_a_before_next_b(b_tag):
    """找 <b> 後面、下一個 <b> 之前的第一個 <a>，避免跨欄位誤抓。"""
    for sib in b_tag.next_siblings:
        if getattr(sib, 'name', None) == 'b':
            break  # 到了下一個欄位，停止
        if getattr(sib, 'name', None) == 'a':
            return sib
    return None


class JAV321Scraper(BaseScraper):
    """
    JAV321 爬蟲

    優點：
    - 資料完整
    - 封面完整（非裁切）
    - 穩定性高
    """

    SEARCH_URL = 'https://www.jav321.com/search'
    SAMPLE_NUMBER = 'SONE-205'

    def probe_plan(self, timeout):
        """測試連線：與真搜尋同一個 POST 入口（post_html 吞狀態碼，所以這裡自己發）。"""
        def send():
            with self._new_session() as session:
                return session.post(self.SEARCH_URL, data={'sn': self.SAMPLE_NUMBER},
                                    headers=DEFAULT_HEADERS, timeout=timeout, stream=True)
        return ProbePlan([ProbeTarget('www.jav321.com', send, ok_404=True)])

    def _get_source_name(self) -> str:
        return "jav321"

    def search(self, number: str) -> Optional[Video]:  # noqa: C901 — 單一 scraper 的逐欄位 HTML 解析（標題/封面/女優/tag/日期…），是同一批 scraper 共有的形狀（非本函式特有債），跨 scraper 的解析器重構不在本 Phase 範圍
        """
        搜尋影片資訊

        Args:
            number: 番號

        Returns:
            Video 物件或 None
        """
        number = self.normalize_number(number)

        if not self.validate_number(number):
            raise ValueError(f"Invalid number format: {number}")

        try:
            # POST 搜尋
            search_url = self.SEARCH_URL
            html = post_html(search_url, data={'sn': number}, timeout=self.config.timeout,
                             source_id=self.source_name, **self._proxy_kwargs())

            if not html:
                return None

            # The POST may follow a redirect straight to a detail page.
            # Its /video/ links are recommendations, not search results.
            soup = BeautifulSoup(html, 'html.parser')
            col9 = soup.select_one('.col-md-9')
            if not col9:
                detail_url = _matching_link(soup, number)
                if not detail_url:
                    return None
                html = get_html(detail_url, timeout=self.config.timeout,
                                source_id=self.source_name, **self._proxy_kwargs())
                if not html:
                    return None
                soup = BeautifulSoup(html, 'html.parser')
                col9 = soup.select_one('.col-md-9')
                if not col9:
                    return None

            main_panel = col9.find_parent(class_='panel-body')
            panel = col9.find_parent(class_='panel') or soup
            title_elem = panel.select_one('h1, h3')
            if title_elem:
                for small in title_elem.select('small'):
                    small.decompose()
            title = title_elem.get_text(strip=True) if title_elem else ''
            identifiers = list(_declared_numbers(col9))
            prefix = leading_catalogue_number(title)
            if prefix:
                identifiers.append(prefix)
            if not identifiers or not all(same_catalogue_number(number, value, padded=True)
                                          for value in identifiers):
                return None
            title = strip_number_prefix(title, prefix or number)
            row = col9.find_parent(class_='row') or main_panel or panel
            img_elem = row.select_one('.col-md-3 img')
            cover_url = img_elem.get('src', '') if img_elem else ''
            if cover_url and not str(cover_url).startswith('http'):
                cover_url = urljoin('https://www.jav321.com', str(cover_url))
            # DMM 圖片：ps.jpg → pl.jpg（小圖 → 大圖）
            if cover_url:
                cover_url = str(cover_url).replace('ps.jpg', 'pl.jpg').replace('/pt/', '/pl/')
                cover_url = _force_https(cover_url)

            # 女優（去重）
            actresses = []
            seen_names = set()
            for a in col9.select('a[href*="/star/"]'):
                name = a.get_text(strip=True)
                if name and name not in seen_names:
                    actresses.append(Actress(name=name))
                    seen_names.add(name)

            # 日期
            date = ''
            date_match = re.search(r'(\d{4}-\d{2}-\d{2})', col9.get_text(' ', strip=True))
            if date_match:
                date = date_match.group(1)

            # 標籤
            tags = []
            for a in col9.select('a[href*="/genre/"], a[href*="/genres/"]'):
                tag = a.get_text(strip=True)
                if tag and tag not in tags:
                    tags.append(tag)

            # 補齊欄位：maker、duration、series（從 .col-md-9 解析）
            maker = ''
            duration: Optional[int] = None
            series = ''
            rating: Optional[float] = None

            for b in col9.find_all('b'):
                label = b.get_text(strip=True).rstrip('：:')
                if label == 'メーカー':
                    a_tag = _find_next_a_before_next_b(b)
                    maker = a_tag.get_text(strip=True) if a_tag else ''
                elif label == '収録時間':
                    sibling = b.next_sibling
                    if sibling:
                        text = str(sibling)
                        m = re.search(r'(\d+)', text)
                        if m:
                            duration = int(m.group(1))
                elif label == 'シリーズ':
                    a_tag = _find_next_a_before_next_b(b)
                    series = a_tag.get_text(strip=True) if a_tag else ''
                elif label == '平均評価':
                    # D5：live 是文字「平均評価: N.N」(0–5)，直接讀、勿 ÷10
                    sibling = b.next_sibling
                    if sibling:
                        m = re.search(r'([0-9.]+)', str(sibling))
                        if m:
                            rating = float(m.group(1))

            # 簡介：主 panel-body 內第一個「非空」的 .row .col-md-12。
            # jav321 詳情頁在真正描述之前常有一個空的 .col-md-12 佔位（見 fixtures
            # jav321_MIDV-018/SONE-103），select_one 會停在空佔位 → summary 恆空；
            # 故 scope 到主 panel-body（避開後續 thumbnail panel）取第一個非空文字。
            summary = ''
            if main_panel:
                for cand in main_panel.select('.row .col-md-12'):
                    text = cand.get_text(strip=True)
                    if text:
                        summary = text
                        break

            # sample_images：跳過封面（href 結尾 /0）
            sample_images = []
            for a_tag in soup.select('a[href*="/snapshot/"]'):
                href = a_tag.get('href', '')
                if href.endswith('/0'):
                    continue
                img = a_tag.find('img')
                if img:
                    src = img.get('src', '')
                    if src and src.startswith('http'):
                        sample_images.append(_force_https(src))
                    elif src:
                        sample_images.append(urljoin('https://www.jav321.com', src))

            if not title and not cover_url:
                return None

            video = Video(
                number=number,
                title=title,
                actresses=actresses,
                date=date,
                maker=maker,
                cover_url=str(cover_url) if cover_url else "",
                tags=tags,
                source=self.source_name,
                detail_url=f'https://www.jav321.com/video/{number.lower()}',
                duration=duration,
                series=series,
                sample_images=sample_images,
                rating=rating,
                summary=summary,
            )

            rate_limit(self.config.delay)

            return video

        except (SourceBlocked, SourceUnreachable):
            raise
        except Exception as e:
            logger.warning(f"JAV321 search failed for {number}: {e}")
            return None

    def search_by_keyword(self, keyword: str, limit: int = 20) -> list[Video]:
        """
        關鍵字搜尋

        Args:
            keyword: 搜尋關鍵字
            limit: 最大結果數

        Returns:
            Video 列表
        """
        try:
            search_url = 'https://www.jav321.com/search'
            html = post_html(search_url, data={'sn': keyword}, timeout=self.config.timeout,
                             source_id=self.source_name, **self._proxy_kwargs())

            if not html:
                return []

            soup = BeautifulSoup(html, 'html.parser')
            results = []

            for item in soup.select('.row .item')[:limit]:
                try:
                    # 提取番號
                    link = item.select_one('a[href*="/video/"]')
                    if not link:
                        continue

                    href = str(link.get('href', ''))
                    number_match = re.search(r'/video/([^/]+)', href)
                    if not number_match:
                        continue

                    number = number_match.group(1).upper()

                    # 遞迴呼叫 search() 取得完整資訊
                    video = self.search(number)
                    if video:
                        results.append(video)

                except Exception as e:
                    logger.debug(f"JAV321 keyword search item failed: {e}")
                    continue

            return results

        except Exception as e:
            logger.warning(f"JAV321 keyword search failed for {keyword}: {e}")
            return []
