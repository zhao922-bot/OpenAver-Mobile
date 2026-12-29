import json
import time
from types import SimpleNamespace

import pytest
from core.database import connection, Video, VideoRepository
from core.mobile_media import MediaIndex
from core.path_utils import to_file_uri
from core.multipart_group import group_rows
from core.mobile_name_check import _part
from core.rename_names import multipart_token
from web.routers import showcase


@pytest.mark.parametrize('markers', [('part01','part02'),('partA','partB'),('R1','R2'),('Disk1','Disk2')])
def test_explicit_markers_preserved_in_all_three_consumers(markers):
    paths = ['ABC-123-'+s+'.mp4' for s in markers]
    groups = group_rows(paths[::-1],lambda p:p)
    assert [g.members for g in groups] == [paths]
    for i,(p,tok) in enumerate(zip(paths,markers),1):
        assert multipart_token(p) == tok.lower()
        assert _part(p[:-4])[0][1] == i
        assert _part(p[:-4])[1] == '-'+tok


def test_single_c_and_bare_number_never_become_explicit_markers():
    for name in ('ABC-123-C.mp4','ABC-123_1.mp4','ABC-123-Part10.mp4','R18-123.mp4'):
        assert not multipart_token(name)


def test_explicit_tokens_must_not_join_different_ids():
    files=[Video(path='ABC-123-cd1.mp4',number='ABC-123'),Video(path='ABC-123-cd2.mp4',number='DEF-234')]
    assert len(group_rows(files,lambda v:v.path)) == 2


@pytest.fixture
def library(tmp_path,monkeypatch):
    folder=tmp_path/'movies'
    folder.mkdir()
    db=tmp_path/'openaver.db'
    connection.init_db(db)
    repo=VideoRepository(db)
    facts={}
    idx=MediaIndex(tmp_path/'facts.sqlite',lambda path: facts[path])
    config={'gallery':{'directories':[{'path':str(folder)}],'min_size_mb':0}}
    monkeypatch.setattr(showcase,'get_db_path',lambda:db)
    monkeypatch.setattr(showcase,'load_config',lambda:config)
    from core import mobile_media
    monkeypatch.setattr(mobile_media,'library_index',lambda db:idx)
    showcase._clear_showcase_groups_cache()

    def add(stem,*,resolution=(1920,1080),seconds=600,minutes=10,num='ABC-123',directory=folder):
        directory.mkdir(exist_ok=True)
        path=directory/(stem+'.mp4')
        path.write_bytes(b'synthetic')
        uri=to_file_uri(str(path))
        facts[str(path)]={'width':resolution[0],'height':resolution[1],'duration_ms':seconds*1000,'codec':'HEVC'}
        repo.upsert(Video(path=uri,number=num,title=stem,duration=minutes,mtime=path.stat().st_mtime,
                          nfo_mtime=1,size_bytes=9))
        return uri

    def read(probe=True, **kwargs):
        if probe:
            idx.register(repo.get_all(),config)
            idx.pulse(active=True)
            limit=time.monotonic()+5
            while idx.status()['pending'] and time.monotonic()<limit:
                time.sleep(.01)
        args=dict(page=1,per_page=45,paged=True,sort='num',order='asc',mobile_view=True)
        res=showcase.get_videos(SimpleNamespace(headers={}),**{**args,**kwargs})
        assert res.status_code==200,res.body
        return json.loads(res.body)
    yield add,read,folder,idx
    idx.stop()
    showcase._clear_showcase_groups_cache()


def test_versions_group_before_paging_and_filter_selects_matching_file(library):
    add,read,folder,index=library
    lo=add("ABC-123 HD")
    hi=add("ABC-123 UHD",resolution=(3840,2160))
    add("ABC-123 same id",directory=folder/'other')
    add("DEF-123 film",num='DEF-123')
    page=read(per_page=1)
    assert page['total']==3 and page['total_pages']==3
    v=page['videos'][0]
    assert v['path']==hi and v['media']['tier']=='4K' and v['part_paths']==[]
    assert [item['path'] for item in v['other_versions']]==[lo]
    assert read(quality='FHD')['videos'][0]['path']==lo
    assert read(q='UHD')['total']==1
    assert read(mobile_view=False)['total']==4
    assert read(quality='8K')['total']==0
    assert index.choose(lo)
    assert not index.choose("file:///not/ours.mp4")
    assert read()['videos'][0]['path']==lo
    assert read(quality='4K')['videos'][0]['path']==hi


@pytest.mark.parametrize('pair',[('-A','-B'),('_1','_2'),('.01','.02'),('-1_8K','-2_8K'),('','-cd2')])
def test_segments_need_evidence_and_do_not_collect_the_subtitled_version(library,pair):
    add,read,_,_=library
    second=add("ABC-123"+pair[1],seconds=300)
    first=add("ABC-123"+pair[0],seconds=300)
    full=add("ABC-123-C")
    card=read()['videos'][0]
    choices=[card]+card.get('other_versions',[])
    assert len(choices)==2
    by_path={v['path']:v for v in choices}
    assert by_path[first]['part_paths']==[first,second]
    assert by_path[first]['media']['duration_ms']==600000
    assert not by_path[full]['part_paths']


def test_duration_or_resolution_mismatch_keeps_whole_versions_separate(library):
    add,read,_,_=library
    add("ABC-123-A")
    add("ABC-123-B")
    add("ABC-123_1",seconds=300)
    add("ABC-123_2",resolution=(3840,2160),seconds=300)
    card=read()['videos'][0]
    assert len(card['other_versions'])==3
    assert all(not v['part_paths'] for v in [card]+card['other_versions'])


def test_two_full_length_copies_do_not_autoplay_even_if_named_cd1_cd2(library):
    add, read, _, _ = library
    copies = {add('ABC-123-cd1'), add('ABC-123-cd2')}
    card, = read()['videos']
    versions = [card, *card['other_versions']]
    assert {v['path'] for v in versions} == copies
    assert not any(v['part_paths'] for v in versions)
    assert len(read(mobile_view=False)['videos']) == 1
    for path in copies:
        detail = json.loads(showcase.get_video(path, mobile_view=True).body)['video']
        assert detail['path'] == path and not detail['part_paths']
        assert detail['other_versions'][0]['path'] != path
        assert json.loads(showcase.lookup_video(path, mobile_view=True).body)['video'] == detail
    assert showcase.delete_video(card['path'], expected=json.dumps([card['path']])).status_code == 200
    assert read()['videos'][0]['path'] != card['path']


def test_partial_numbered_set_with_the_complete_cut_separates_versions(library):
    add, read, _, _ = library
    full = add('ABC-123')
    pieces = [add(f'ABC-123-cd{i}', seconds=300) for i in (1, 2)]
    card, = read()['videos']
    versions = {v['path']:v['part_paths'] for v in [card, *card['other_versions']]}
    assert versions == {full:[], pieces[0]:pieces}


def test_pending_probe_exposes_unknown_instead_of_believing_filename(library):
    add,read,_,_=library
    add("ABC-123 8K")
    result=read(probe=False)
    assert result['media_status']['pending']==1
    assert result['videos'][0].get('media')=={}
    assert not read(probe=False,quality='8K')['videos']


def test_removing_an_inferred_playlist_only_removes_confirmed_index_rows(library):
    add, read, folder, _ = library
    one = add('ABC-123_1', seconds=300)
    two = add('ABC-123_2', seconds=300)
    full = add('ABC-123-C')
    read()
    for unexpected in ([one], [one, full], [one, two, full], [two, one], []):
        assert showcase.delete_video(one, expected=json.dumps(unexpected)).status_code == 409
    assert len(read()['videos'][0]['other_versions']) == 1
    ok = showcase.delete_video(one, expected=json.dumps([one, two]))
    assert json.loads(ok.body)['deleted'] == 2
    remaining, = read()['videos']
    assert remaining['path'] == full and not remaining['other_versions']
    assert len(list(folder.glob('*.mp4'))) == 3


def test_disallow_expanding_a_stale_delete_to_newly_joined_segments(library):
    add, read, folder, _ = library
    one = add('ABC-123-cd1', seconds=300)
    read()
    two = add('ABC-123-cd2', seconds=300)
    assert showcase.delete_video(one, expected=json.dumps([one])).status_code == 409
    assert read()['videos'][0]['part_paths'] == [one, two]
    assert len(list(folder.glob('*.mp4'))) == 2


def test_verified_aliases_are_shown_once_on_cards_details_and_in_search_without_rewriting_cast(library):
    from core.database import AliasRepository
    add,read,folder,idx=library
    path=add('TST-111',num='TST-111')
    db=showcase.get_db_path()
    repo=VideoRepository(db)
    video=repo.get_by_path(path)
    video.actresses=['Original','Confirmed','Another']
    repo.upsert(video)
    AliasRepository(db).add('Confirmed',['Original','Former'])
    result=read()['videos'][0]
    assert result['actresses']=='Confirmed,Another'
    assert read(q='former')['videos'][0]['path']==path
    assert read(actress='Confirmed')['total']==1
    assert showcase._mobile_for_path(db,path,showcase.load_config(),'en')['actresses']=='Confirmed,Another'
    assert repo.get_by_path(path).actresses == ['Original','Confirmed','Another']


def test_local_cast_override_is_reversible_survives_scan_and_does_not_change_nfo_or_other_editions(library):
    from core.database import AliasRepository
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    add,read,folder,idx=library
    one,two=[add('ABC-123-cd'+str(x),seconds=300) for x in (1,2)]
    other=add('ABC-123-4K',resolution=(3840,2160),seconds=1200)
    nfo=folder/'ABC-123.nfo'
    nfo.write_bytes(b'<movie><actor><name>A</name></actor></movie>')
    db=showcase.get_db_path()
    repo=VideoRepository(db)
    for uri in (one,two,other):
        video=repo.get_by_path(uri)
        video.actresses=['A','Keep'] if uri!=two else ['B']
        repo.upsert(video)
    AliasRepository(db).add('Main',['A'])
    read()
    app=FastAPI()
    app.include_router(showcase.router)
    url='/api/showcase/video/cast'
    with TestClient(app) as client:
        def get():
            res=client.get(url,params={'path':one})
            assert res.status_code==200,res.text
            return res.json()
        info=get()
        assert info['names']==['A','Keep'] and info['display']==['Main','Keep']
        assert info['parts']==2 and not info['custom']
        args={'path':one, 'names':['New','Keep','New'],'revision':info['revision']}
        assert client.post(url,json={**args,'names':['Bad/Name']}).status_code==400
        response=client.post(url,json=args)
        assert response.status_code==200, response.text
        assert response.json()['custom'] and response.json()['display']==['New','Keep']
        assert client.post(url,json=args).status_code==409
        for uri in (one,two):
            assert repo.get_by_path(uri).actresses==['New','Keep']
            stale=repo.get_by_path(uri)
            stale.actresses=['old']
            repo.upsert_batch([stale])
            repo.upsert(stale)
            assert repo.get_by_path(uri).actresses==['New','Keep']
        assert repo.get_by_path(other).actresses==['A','Keep']
        assert read(actress='New')['total']==1
        assert client.post(url,json={'path':one,'revision':get()['revision'],'restore':True}).json()['success']
        assert repo.get_by_path(one).actresses==['A','Keep']
        assert repo.get_by_path(two).actresses==['B']
        assert not get()['custom']
        assert nfo.read_bytes()==b'<movie><actor><name>A</name></actor></movie>'
        assert client.get(url,params={'path':'file:///unknown.mp4'}).status_code==404


def test_cast_source_follows_the_actual_winner_and_survives_manual_restore(library, monkeypatch):
    from core import database, mobile_cast, mobile_download, gallery_scanner
    from core.similar.ranker_cache import SimilarRankerCache
    from unittest.mock import Mock

    add, _, folder, _ = library
    db = folder.parent / "openaver.db"
    monkeypatch.setattr(database, "get_db_path", lambda: db)
    monkeypatch.setattr(mobile_download, "load_config", lambda: {})
    old = add("QA-701")
    assert mobile_cast.cast(db, [old])["source"] == "unknown"
    bad = mobile_download._download_meta({"actor": "A", "actor_source": "https://example.org/?secret=private"})
    assert "actor_source" not in bad
    common = mobile_download._download_meta({"actor": "Search credit", "actor_source": "JavBus"})
    assert common["actor_source"] == "JavBus"
    path = folder / "QA-702.mp4"
    path.write_bytes(b"synthetic")
    uri = mobile_download._index(path, common)
    get = lambda: mobile_cast.cast(db, [uri])
    assert get()["names"] == ["Search credit"]
    assert get()["source"] == "search:JavBus"
    row = gallery_scanner.VideoScanner().scan_file(str(path))
    repo = VideoRepository(db)
    video = Video.from_video_info(row)
    video.preserve_existing_metadata(repo.get_by_path(uri))
    repo.upsert_batch([video])
    assert get()["source"] == "search:JavBus"
    inv = Mock()
    monkeypatch.setattr(SimilarRankerCache, "invalidate", inv)
    mobile_cast.cast(db, [uri], mobile_cast.CastEdit(path=uri, names=["Mine"], revision=get()["revision"]))
    assert get()["source"] == "manual"
    assert get()["before"] == [{"source": "search:JavBus", "names": ["Search credit"]}]
    inv.assert_called_once()
    path.with_suffix(".nfo").write_text("<movie><actor><name>Later</name></actor></movie>")
    repo.upsert(Video.from_video_info(gallery_scanner.VideoScanner().scan_file(str(path))))
    mobile_cast.cast(db, [uri], mobile_cast.CastEdit(path=uri, restore=True, revision=get()["revision"]))
    assert get()["source"] == "search:JavBus" and get()["names"] == ["Search credit"]
    assert get()["before"] == []
    repo.upsert(Video.from_video_info(gallery_scanner.VideoScanner().scan_file(str(path))))
    assert get()["source"] == "nfo" and get()["names"] == ["Later"]
    other = folder / "QA-703.mp4"
    other.write_bytes(b"synthetic")
    other.with_suffix(".nfo").write_text("<movie><actor><name>Local</name></actor></movie>")
    nfo = mobile_cast.cast(db, [mobile_download._index(other, common)])
    assert nfo["names"] == ["Local"] and nfo["source"] == "nfo"
