"""All app variants must have a single, resolvable launcher after installation."""
from pathlib import Path
import re
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
MAIN = ROOT / 'app/src/main'
RES = MAIN / 'res'
ANDROID = '{http://schemas.android.com/apk/res/android}'


def test_all_presets_have_a_valid_launcher_and_share_the_brand_mark():
    aliases = ET.parse(MAIN / 'AndroidManifest.xml').findall('./application/activity-alias')
    colors = {el.get('name'): el.text for el in ET.parse(RES/'values/launcher_colors.xml').findall('color')}
    seen, enabled = set(), []
    for node in aliases:
        name = node.get(ANDROID + 'name')
        assert name.startswith('$' + '{applicationId}.launcher.C')
        tone = name[-6:]
        assert tone not in seen
        seen.add(tone)
        if node.get(ANDROID + 'enabled') == 'true':
            enabled.append(tone)
        assert node.get(ANDROID + 'targetActivity') == '.LauncherActivity'
        assert node.get(ANDROID + 'exported') == 'true'
        assert node.find('intent-filter/category').get(ANDROID + 'name') == 'android.intent.category.LAUNCHER'
        icon = node.get(ANDROID + 'icon').split('/')[1]
        adaptive = ET.parse(RES/'mipmap-anydpi-v26'/(icon+'.xml'))
        background = adaptive.find('background').get(ANDROID+'drawable').split('/')[1]
        assert colors[background] == '#' + tone
        mark = adaptive.find('foreground').get(ANDROID+'drawable').split('/')[1]
        assert (RES/'drawable'/(mark+'.xml')).exists()
    choices = (ROOT/'flutter_ui/lib/features/settings/accent_picker.dart').read_text('utf8')
    section = choices.split('static const _choices')[1].split('];')[0]
    assert {v.upper() for v in re.findall(r'0xff([a-f\d]{6})',section)} <= seen
    assert enabled == ['FF8A4C']
    assert len(ET.parse(MAIN/'AndroidManifest.xml').findall('./application/activity/intent-filter/category')) == 0


def test_color_swap_does_not_remove_the_running_main_task():
    activities = ET.parse(MAIN/'AndroidManifest.xml').findall('./application/activity')
    router = next(node for node in activities if node.get(ANDROID + 'name') == '.LauncherActivity')
    assert router.get(ANDROID + 'noHistory') == 'true'
    assert router.get(ANDROID + 'excludeFromRecents') == 'true'
    assert router.get(ANDROID + 'taskAffinity').endswith('.entry')
    redirect = (MAIN/'java/dev/openaver/mobile/LauncherActivity.java').read_text('utf8')
    assert 'FLAG_ACTIVITY_NEW_TASK' in redirect and 'finish()' in redirect
    assert 'getExtras()' not in redirect and 'FLAG_ACTIVITY_CLEAR_TASK' not in redirect
