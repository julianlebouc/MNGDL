"""Unit tests for multi-source connectors, cross-source volume mapping, and chunking."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from mngdl.cbz_builder import build_volume_cbz
from mngdl.gui.widgets import _SOURCE_BADGE_COLORS
from mngdl.models import ChapterInfo, MangaInfo
from mngdl.sources.animesama import AnimeSamaSource
from mngdl.sources.astralmanga import AstralMangaSource
from mngdl.sources.bigsolo import BigSoloSource
from mngdl.sources.blossomscans import BlossomScansSource
from mngdl.sources.dassouscan import DassouScanSource
from mngdl.sources.flamecomics import FlameComicsSource
from mngdl.sources.fmteam import FMTeamSource
from mngdl.sources.furyosociety import FuryoSocietySource
from mngdl.sources.lanortrad import LanorTradSource
from mngdl.sources.lelmanga import LelmangaSource
from mngdl.sources.lelscanfr import LelscanFRSource
from mngdl.sources.manager import SOURCE_CHOICES, SourceManager
from mngdl.sources.mangacorporation import MangaCorporationSource
from mngdl.sources.mangakatana import MangaKatanaSource
from mngdl.sources.mangapill import MangaPillSource
from mngdl.sources.mangascantrad import MangaScantradSource
from mngdl.sources.mangaskai import MangasKaiSource
from mngdl.sources.pantheonscan import PantheonScanSource
from mngdl.sources.parsing import decode_nuxt3_payload, extract_json_array_after, parse_fr_chapter_label
from mngdl.sources.poseidonscans import PoseidonScansSource
from mngdl.sources.punkrecordz import PunkRecordzSource
from mngdl.sources.scantradunion import ScantradUnionSource
from mngdl.sources.scanvf import ScanVFSource
from mngdl.sources.solarisscans import SolarisScansSource
from mngdl.sources.sushiscan import SushiScanSource
from mngdl.sources.tcbscans import TCBScansSource
from mngdl.sources.teamscanr import TeamScanRSource
from mngdl.sources.weebcentral import WeebCentralSource
from mngdl.sources.yureiscan import YureiScanSource
from mngdl.utils import group_chapters_by_volume, normalize_chapter_number


def _html_resp(html: str, status: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.text = html
    resp.headers = {}
    resp.raise_for_status.return_value = None
    return resp


def _json_resp(data: object, status: int = 200) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = data
    resp.headers = {}
    resp.raise_for_status.return_value = None
    return resp


def test_normalize_chapter_number() -> None:
    assert normalize_chapter_number("001") == "1"
    assert normalize_chapter_number("010.50") == "10.5"
    assert normalize_chapter_number("12.0") == "12"
    assert normalize_chapter_number("") == ""


def test_sushiscan_search_volumes_and_ts_reader() -> None:
    session = MagicMock()
    session.headers = {}
    search_html = """
    <div class="bsx">
      <a href="https://sushiscan.net/catalogue/one-piece/" title="One Piece">
        <img data-src="https://sushiscan.net/wp-content/uploads/op.jpg" />
      </a>
    </div>
    """
    series_html = """
    <h1 class="entry-title">One Piece</h1>
    <div class="thumb"><img src="https://sushiscan.net/wp-content/uploads/op.jpg" /></div>
    <div class="entry-content" itemprop="description">Aventure pirate.</div>
    <div class="mgen"><a>Action</a><a>Aventure</a></div>
    <div id="chapterlist">
      <a href="https://sushiscan.net/one-piece-chapitre-100/"><span class="chapternum">Chapitre 100</span></a>
      <a href="https://sushiscan.net/one-piece-volume-1/"><span class="chapternum">Volume 1</span></a>
    </div>
    """
    reader_html = """
    <script>ts_reader.run({"sources":[{"source":"CDN","images":["https://sushiscan.net/p1.jpg","//sushiscan.net/p2.png"]}]});</script>
    """
    session.get.side_effect = [_html_resp(search_html), _html_resp(series_html), _html_resp(reader_html)]

    src = SushiScanSource(session=session)
    results = src.search("One Piece", "fr")
    assert len(results) == 1
    assert results[0].source_id == "sushiscan"
    assert results[0].direct_cover_url == "https://sushiscan.net/wp-content/uploads/op.jpg"

    manga, chapters, _ = src.load_series(results[0], "fr")
    assert manga.descriptions["fr"] == "Aventure pirate."
    assert len(chapters) == 2
    assert chapters[0].chapter == "100" and not chapters[0].is_volume_bundle
    assert chapters[1].volume == "1" and chapters[1].is_volume_bundle

    urls = src.get_chapter_image_urls(chapters[1])
    assert urls == ["https://sushiscan.net/p1.jpg", "https://sushiscan.net/p2.png"]


def test_fmteam_search_load_and_pages() -> None:
    session = MagicMock()
    session.headers = {}
    session.get.side_effect = [
        _json_resp({"comics": [{"slug": "kingdom", "title": "Kingdom", "author": "Hara", "genres": [{"name": "Seinen"}]}]}),
        _json_resp({"comic": {"chapters": [{"volume": 1, "chapter": 1, "title": "Ch1", "url": "/read/kingdom/fr/ch/1"}]}}),
        _json_resp({"chapter": {"pages": ["https://fmteam.fr/img/1.jpg", "https://fmteam.fr/img/2.jpg"]}}),
    ]

    src = FMTeamSource(session=session)
    results = src.search("king", "fr")
    assert len(results) == 1 and results[0].id == "kingdom"

    _, chapters, _ = src.load_series(results[0], "fr")
    assert len(chapters) == 1 and chapters[0].volume == "1" and chapters[0].chapter == "1"

    urls = src.get_chapter_image_urls(chapters[0])
    assert urls == ["https://fmteam.fr/img/1.jpg", "https://fmteam.fr/img/2.jpg"]


def test_weebcentral_and_mangapill_parsers() -> None:
    wc_session = MagicMock()
    wc_session.headers = {}
    wc_search = """
    <article>
      <a href="/series/01ABC/Berserk">Berserk</a>
      <img src="https://temp.compsci88.com/cover/fallback/01ABC.jpg" />
    </article>
    """
    wc_detail = "<h1>Berserk</h1><p>" + ("Dark fantasy epic " * 5) + "</p>"
    wc_chapters = """
    <a href="/chapters/01CH1">Chapter 1 Last Read 2025-01-01</a>
    <a href="/chapters/01CH2">Chapter 2 Last Read 2025-01-01</a>
    """
    wc_images = '<img src="https://hot.planeptune.us/manga/Berserk/0001-001.png" />'
    wc_session.get.side_effect = [
        _html_resp(wc_search),
        _html_resp(wc_detail),
        _html_resp(wc_chapters),
        _html_resp(wc_images),
    ]

    wc = WeebCentralSource(session=wc_session)
    res_wc = wc.search("Berserk", "en")
    assert len(res_wc) == 1 and res_wc[0].title == "Berserk"
    _, chs_wc, _ = wc.load_series(res_wc[0], "en")
    assert [c.chapter for c in chs_wc] == ["1", "2"]
    assert wc.get_chapter_image_urls(chs_wc[0]) == ["https://hot.planeptune.us/manga/Berserk/0001-001.png"]

    mp_session = MagicMock()
    mp_session.headers = {}
    mp_search = '<div><img data-src="https://cdn.example/1.jpeg" /><a href="/manga/1/berserk">Berserk</a></div>'
    mp_detail = (
        "<h1>Berserk</h1>"
        "<p>Due to recent updates in manga reading communities we have decided to discontinue supporting manhwa.</p>"
        "<p>" + ("Guts the Black Swordsman travels across Midland. " * 2) + "</p>"
        '<a href="/chapters/1-1">Chapter 1</a>'
    )
    mp_imgs = '<img class="js-page" data-src="https://cdn.example/p1.jpeg" />'
    mp_session.get.side_effect = [_html_resp(mp_search), _html_resp(mp_detail), _html_resp(mp_imgs)]

    mp = MangaPillSource(session=mp_session)
    res_mp = mp.search("Berserk", "en")
    assert len(res_mp) == 1 and res_mp[0].direct_cover_url == "https://cdn.example/1.jpeg"
    m_mp, chs_mp, _ = mp.load_series(res_mp[0], "en")
    assert "Black Swordsman" in m_mp.descriptions["en"]
    assert mp.get_chapter_image_urls(chs_mp[0]) == ["https://cdn.example/p1.jpeg"]


def test_cross_source_mapping_native_bundles_and_chunking(tmp_path: Path) -> None:
    chapters = [
        ChapterInfo(id="v1", volume="1", chapter="", title="Volume 1", language="fr", pages=-1, source_id="sushiscan", is_volume_bundle=True),
        ChapterInfo(id="c1", volume="", chapter="1", title="Ch 1", language="fr", pages=-1, source_id="sushiscan"),
        ChapterInfo(id="c8", volume="", chapter="8", title="Ch 8", language="fr", pages=-1, source_id="sushiscan"),
        ChapterInfo(id="c99", volume="", chapter="99", title="Ch 99", language="fr", pages=-1, source_id="sushiscan"),
        ChapterInfo(id="c100", volume="", chapter="100", title="Ch 100", language="fr", pages=-1, source_id="sushiscan"),
        ChapterInfo(id="c101", volume="", chapter="101", title="Ch 101", language="fr", pages=-1, source_id="sushiscan"),
    ]
    # Chapter 1 -> Vol 1 (superseded by native bundle v1), Chapter 8 -> Vol 2, Chapters 99..101 -> uncategorized chunked by 2
    mapping = {"1": "1", "8": "2"}
    vols = group_chapters_by_volume(chapters, chapter_to_volume=mapping, chunk_uncategorized=2)
    assert [v.volume_key for v in vols] == ["1", "2", "Pack 01", "Pack 02"]
    assert vols[0].chapters[0].is_volume_bundle is True
    assert vols[1].chapters[0].id == "c8"
    assert [c.chapter for c in vols[2].chapters] == ["99", "100"]
    assert [c.chapter for c in vols[3].chapters] == ["101"]

    # Verify SourceManager integration with build_volume_cbz
    mgr = SourceManager()
    fake_src = MagicMock()
    fake_src.get_chapter_image_urls.return_value = ["https://cdn.example/1.jpg"]
    fake_src.download_bytes.return_value = b"\xff\xd8\xff\xe0" + b"\x00" * 24
    mgr.sources["sushiscan"] = fake_src

    manga = MangaInfo(id="m1", title="Test Multi", source_id="sushiscan", source_url="https://sushiscan.net/catalogue/test/")
    out = build_volume_cbz(
        manga=manga,
        volume=vols[0],
        output_dir=tmp_path,
        language="fr",
        client=mgr,
        include_cover=False,
    )
    assert out.exists() and out.name == "Test Multi - Volume 01.cbz"


def test_scantradunion_and_tcbscans_parsers() -> None:
    su_session = MagicMock()
    su_session.headers = {}
    su_proj = '<a href="https://scantrad-union.com/manga/aiki/">Aiki Terminé</a>'
    su_detail = (
        '<h1>Aiki</h1>'
        '<div class="manga-cover"><img src="/wp-content/uploads/aiki.jpg" /></div>'
        '<a href="https://scantrad-union.com/read/aiki/chapter-1.00/page-1/">Lire</a>'
    )
    su_reader = (
        '<script>var p=["https://scantrad-union.com/wp-manga/aiki/p00.jpg",'
        '"https://scantrad-union.com/wp-manga/aiki/p01.jpg"];</script>'
    )
    su_session.get.side_effect = [_html_resp(su_proj), _html_resp(su_detail), _html_resp(su_reader)]

    su = ScantradUnionSource(session=su_session)
    res_su = su.search("aiki", "fr")
    assert len(res_su) == 1 and res_su[0].title == "Aiki" and res_su[0].status == "Terminé"
    _, chs_su, _ = su.load_series(res_su[0], "fr")
    assert len(chs_su) == 1 and chs_su[0].chapter == "1"
    assert su.get_chapter_image_urls(chs_su[0]) == [
        "https://scantrad-union.com/wp-manga/aiki/p00.jpg",
        "https://scantrad-union.com/wp-manga/aiki/p01.jpg",
    ]

    tcb_session = MagicMock()
    tcb_session.headers = {}
    tcb_proj = '<div><div><img src="/cover.jpg"/><a href="/mangas/8/attack-on-titan">Attack on Titan</a></div></div>'
    tcb_detail = '<h1>Attack on Titan</h1><a href="/chapters/1/aot-ch-1">Chapter 1</a>'
    tcb_reader = '<picture><img src="https://cdn.onepiecechapters.com/1.jpg"/></picture>'
    tcb_session.get.side_effect = [_html_resp(tcb_proj), _html_resp(tcb_detail), _html_resp(tcb_reader)]

    tcb = TCBScansSource(session=tcb_session)
    res_tcb = tcb.search("titan", "en")
    assert len(res_tcb) == 1 and res_tcb[0].title == "Attack on Titan"
    _, chs_tcb, _ = tcb.load_series(res_tcb[0], "en")
    assert len(chs_tcb) == 1 and chs_tcb[0].chapter == "1"
    assert tcb.get_chapter_image_urls(chs_tcb[0]) == ["https://cdn.onepiecechapters.com/1.jpg"]


def test_mangakatana_and_flamecomics_parsers() -> None:
    mk_session = MagicMock()
    mk_session.headers = {}
    mk_search = (
        '<div id="book_list"><div class="item"><div class="wrap_img"><img src="https://mangakatana.com/c.jpg"/></div>'
        '<h3 class="title"><a href="https://mangakatana.com/manga/bleach.1">Bleach</a></h3></div></div>'
    )
    mk_detail = (
        '<div id="single_book"><h1 class="heading">Bleach</h1><div class="cover"><img src="/c.jpg"/></div></div>'
        '<div class="chapters"><a href="https://mangakatana.com/manga/bleach.1/c1">Chapter 1</a></div>'
    )
    mk_reader = "<script>var thzq=['https://i1.mangakatana.com/0.jpg','https://i1.mangakatana.com/1.jpg'];</script>"
    mk_session.get.side_effect = [_html_resp(mk_search), _html_resp(mk_detail), _html_resp(mk_reader)]

    mk = MangaKatanaSource(session=mk_session)
    res_mk = mk.search("Bleach", "en")
    assert len(res_mk) == 1 and res_mk[0].title == "Bleach"
    _, chs_mk, _ = mk.load_series(res_mk[0], "en")
    assert len(chs_mk) == 1 and chs_mk[0].chapter == "1"
    assert mk.get_chapter_image_urls(chs_mk[0]) == ["https://i1.mangakatana.com/0.jpg", "https://i1.mangakatana.com/1.jpg"]

    fl_session = MagicMock()
    fl_session.headers = {}
    fl_browse = (
        '<script id="__NEXT_DATA__" type="application/json">'
        '{"props":{"pageProps":{"series":[{"series_id":165,"title":"Solo Test","cover":"thumb.webp","tags":["Action"]}]}}}'
        "</script>"
    )
    fl_detail = (
        '<script id="__NEXT_DATA__" type="application/json">'
        '{"props":{"pageProps":{"series":{"description":"Epic story"},"chapters":[{"chapter":"1.00","token":"abc123","title":"Start"}]}}}'
        "</script>"
    )
    fl_reader = (
        '<script id="__NEXT_DATA__" type="application/json">'
        '{"props":{"pageProps":{"chapter":{"series_id":165,"token":"abc123","images":{"1":{"name":"p2.jpg"},"0":{"name":"p1.jpg"}}}}}}'
        "</script>"
    )
    fl_session.get.side_effect = [_html_resp(fl_browse), _html_resp(fl_detail), _html_resp(fl_reader)]

    fl = FlameComicsSource(session=fl_session)
    res_fl = fl.search("Solo", "en")
    assert len(res_fl) == 1 and res_fl[0].direct_cover_url == "https://cdn.flamecomics.xyz/uploads/images/series/165/thumb.webp"
    m_fl, chs_fl, _ = fl.load_series(res_fl[0], "en")
    assert m_fl.descriptions["en"] == "Epic story"
    assert chs_fl[0].chapter == "1"
    assert fl.get_chapter_image_urls(chs_fl[0]) == [
        "https://cdn.flamecomics.xyz/uploads/images/series/165/abc123/p1.jpg",
        "https://cdn.flamecomics.xyz/uploads/images/series/165/abc123/p2.jpg",
    ]


def test_animesama_search_custom_list_and_images() -> None:
    session = MagicMock()
    session.headers = {}
    search_html = """
    <div class="as-carte as-carte-oeuvre" data-nom="Yofukashi no Uta" data-url="/catalogue/yofukashi-no-uta/">
      <a class="as-carte-lien" href="https://anime-sama.tv/catalogue/yofukashi-no-uta">
        <div class="as-carte-image"><img src="https://cdn.example/yofukashi.webp" /></div>
      </a>
    </div>
    """
    series_html = """
    <h4 id="titreOeuvre">Yofukashi no Uta</h4>
    <h4 id="titreAlter">Call of the Night, Song of the Night Walkers</h4>
    <h2>Synopsis</h2><p>Histoire nocturne.</p>
    <h2>Genres</h2><p>Romance, Surnaturel</p>
    <script>/* panneauScan("nom", "scan/vf"); */ panneauScan("Scans", "scan/vf");</script>
    """
    panel_html = """
    <h4 id="titreOeuvre">Yofukashi no Uta</h4>
    <script>
      resetListe();
      creerListe(1, 2);
      newSP(2.5);
      finirListe(3);
    </script>
    """
    nb_json = {"1": 20, "2": 18, "3": 10, "4": 17}
    session.get.side_effect = [
        _html_resp(search_html),
        _html_resp(series_html),
        _html_resp(panel_html),
        _json_resp(nb_json),
    ]

    src = AnimeSamaSource(session=session)
    res = src.search("yofukashi", "fr")
    assert len(res) == 1 and res[0].title == "Yofukashi no Uta"

    manga, chs, _ = src.load_series(res[0], "fr")
    assert "Call of the Night" in manga.alt_titles.values()
    assert manga.descriptions["fr"] == "Histoire nocturne."
    assert [(c.chapter, c.pages) for c in chs] == [("1", 20), ("2", 18), ("2.5", 10), ("3", 17)]

    urls = src.get_chapter_image_urls(chs[2])
    assert len(urls) == 10
    assert urls[0] == "https://anime-sama.tv/s2/scans/Yofukashi%20no%20Uta/3/1.jpg"
    assert urls[-1] == "https://anime-sama.tv/s2/scans/Yofukashi%20no%20Uta/3/10.jpg"


def test_scanvf_lelmanga_and_lelscanfr_parsers() -> None:
    sv_session = MagicMock()
    sv_session.headers = {}
    sv_search = {"suggestions": [{"value": "One Piece", "data": "one_piece"}]}
    sv_series = (
        '<div class="boxed"><img src="/uploads/manga/one_piece/cover.jpg" alt="One Piece" /></div>'
        '<dl class="dl-horizontal"><dt>Auteur(s)</dt><dd>Oda</dd></dl>'
        '<div class="well"><p>Roi des pirates.</p></div>'
        '<div class="chapters"><a href="https://www.scan-vf.net/one_piece/chapitre-1201">One Piece 1201</a></div>'
    )
    sv_reader = '<div id="all"><img data-src=" https://www.scan-vf.net/uploads/1201/01.webp " /></div>'
    sv_session.get.side_effect = [_json_resp(sv_search), _html_resp(sv_series), _html_resp(sv_reader)]

    sv = ScanVFSource(session=sv_session)
    res_sv = sv.search("one piece", "fr")
    assert len(res_sv) == 1 and res_sv[0].title == "One Piece"
    m_sv, chs_sv, _ = sv.load_series(res_sv[0], "fr")
    assert m_sv.authors == ["Oda"] and chs_sv[0].chapter == "1201"
    assert sv.get_chapter_image_urls(chs_sv[0]) == ["https://www.scan-vf.net/uploads/1201/01.webp"]

    lm_session = MagicMock()
    lm_session.headers = {}
    lm_search = '<div class="bsx"><a href="https://www.lelmanga.com/manga/one-piece" title="One Piece"></a></div>'
    lm_series = (
        '<h1 class="entry-title">One PieceScan VF</h1>'
        '<div id="chapterlist"><a href="https://www.lelmanga.com/one-piece-10"><span class="chapternum">Chapitre 10</span></a></div>'
    )
    lm_reader = '<script>ts_reader.run({"sources":[{"images":["https://www.lelmanga.com/01.webp"]}]});</script>'
    lm_session.get.side_effect = [_html_resp(lm_search), _html_resp(lm_series), _html_resp(lm_reader)]

    lm = LelmangaSource(session=lm_session)
    res_lm = lm.search("one piece", "fr")
    assert len(res_lm) == 1
    m_lm, chs_lm, _ = lm.load_series(res_lm[0], "fr")
    assert m_lm.title == "One Piece" and chs_lm[0].chapter == "10"
    assert lm.get_chapter_image_urls(chs_lm[0]) == ["https://www.lelmanga.com/01.webp"]

    ls_session = MagicMock()
    ls_session.headers = {}
    ls_search = '<div id="card-real"><a href="https://www.lelscanfr.com/manga/chainsaw-man"><img data-src="/cov.webp"/><h3>Chainsaw Man</h3></a></div>'
    ls_p1 = (
        '<h1>Chainsaw Man [Manga]</h1>'
        '<a href="https://www.lelscanfr.com/manga/chainsaw-man/2">Ch 2</a>'
        '<a href="https://www.lelscanfr.com/manga/chainsaw-man?page=2">2</a>'
    )
    ls_p2 = '<a href="https://www.lelscanfr.com/manga/chainsaw-man/1">Ch 1</a>'
    ls_reader = '<div id="chapter-container"><img data-src="https://www.lelscanfr.com/storage/1.webp"/></div>'
    ls_session.get.side_effect = [_html_resp(ls_search), _html_resp(ls_p1), _html_resp(ls_p2), _html_resp(ls_reader)]

    ls = LelscanFRSource(session=ls_session)
    res_ls = ls.search("chainsaw", "fr")
    assert len(res_ls) == 1 and res_ls[0].title == "Chainsaw Man"
    m_ls, chs_ls, _ = ls.load_series(res_ls[0], "fr")
    assert m_ls.title == "Chainsaw Man" and [c.chapter for c in chs_ls] == ["2", "1"]
    assert ls.get_chapter_image_urls(chs_ls[0]) == ["https://www.lelscanfr.com/storage/1.webp"]


def test_source_manager_combines_sources_and_volumes_per_language() -> None:
    md_client = MagicMock()
    md_client.find_volume_mapping_and_covers.return_value = (
        {"1": "1", "2": "1", "130": "14"},
        {},
        MangaInfo(id="md1", title="Yofukashi no Uta", alt_titles={"en": "Call of the Night"}),
    )
    al_client = MagicMock()
    al_client.fetch_metadata.return_value = None

    mgr = SourceManager(mangadex_client=md_client, anilist_client=al_client)

    sushi_src = MagicMock()
    sushi_src.source_id = "sushiscan"
    sushi_src.display_name = "SushiScan (VF)"
    sushi_src.supports_language.side_effect = lambda l: l == "fr"
    sushi_src.search.side_effect = lambda q, *a, **kw: (
        [MangaInfo(id="ss1", title="Call of the Night", source_id="sushiscan", available_languages=["fr"])]
        if "call" in q.lower()
        else []
    )
    sushi_src.load_series.return_value = (
        MangaInfo(id="ss1", title="Call of the Night", source_id="sushiscan"),
        [ChapterInfo(id="ss_v1", volume="1", chapter="", title="Volume 1", language="fr", pages=-1, source_id="sushiscan", is_volume_bundle=True)],
        {},
    )

    as_src = MagicMock()
    as_src.source_id = "animesama"
    as_src.display_name = "Anime-Sama (VF)"
    as_src.supports_language.side_effect = lambda l: l == "fr"
    as_src.search.side_effect = lambda q, *a, **kw: [
        MangaInfo(
            id="as1",
            title="Yofukashi no Uta",
            source_id="animesama",
            alt_titles={"en": "Call of the Night"},
            available_languages=["fr"],
        ),
        MangaInfo(
            id="as_spinoff",
            title="Yofukashi no Uta - Rakuen-hen",
            source_id="animesama",
            available_languages=["fr"],
        ),
    ]
    as_src.load_series.return_value = (
        MangaInfo(id="as1", title="Yofukashi no Uta", source_id="animesama"),
        [
            ChapterInfo(id="as_c1", volume="", chapter="1", title="Chapitre 1", language="fr", pages=20, source_id="animesama"),
            ChapterInfo(id="as_c130", volume="", chapter="130", title="Chapitre 130", language="fr", pages=19, source_id="animesama"),
        ],
        {},
    )

    en_src = MagicMock()
    en_src.source_id = "weebcentral"
    en_src.display_name = "WeebCentral (EN)"
    en_src.supports_language.side_effect = lambda l: l == "en"

    # Replace sources with deterministic mocks
    mgr.sources = {"animesama": as_src, "sushiscan": sushi_src, "weebcentral": en_src}

    results, warnings = mgr.search("yofukashi no uta", "fr", source_id="auto")
    assert warnings == []
    # Main series merged into 1 unified entry (via alt-title boost on sushiscan!), spin-off kept separate
    assert len(results) == 2
    main = results[0]
    assert main.source_id == "combined"
    assert {s.source_id for s in main.merged_sources} == {"animesama", "sushiscan"}
    assert results[1].title == "Yofukashi no Uta - Rakuen-hen"

    loaded = mgr.load_series_enriched(main, "fr", use_anilist=False)
    assert set(loaded.active_source_ids) == {"animesama", "sushiscan"}
    vols = group_chapters_by_volume(loaded.chapters, chapter_to_volume=loaded.chapter_to_volume, preferred_lang="fr")
    assert [v.volume_key for v in vols] == ["1", "14"]
    assert vols[0].chapters[0].source_id == "sushiscan" and vols[0].chapters[0].is_volume_bundle
    assert vols[1].chapters[0].source_id == "animesama" and vols[1].chapters[0].chapter == "130"


def test_parsing_helpers() -> None:
    assert parse_fr_chapter_label("Volume 03") == ("3", "", True)
    assert parse_fr_chapter_label("Tome 12", "https://ex.com/tome-12/") == ("12", "", True)
    assert parse_fr_chapter_label("Chapitre 105.5") == ("", "105.5", False)

    rsc = '1:{"chapters":[{"id":"c1","items":[1,2]},{"id":"c2","items":[]}]}'
    assert extract_json_array_after(rsc, "chapters") == [
        {"id": "c1", "items": [1, 2]},
        {"id": "c2", "items": []},
    ]
    escaped_rsc = r'\"images\":[{\"url\":\"https://cdn.ex/1.jpg\"}]'
    assert extract_json_array_after(escaped_rsc, "images") == [{"url": "https://cdn.ex/1.jpg"}]

    raw_nuxt = [["ShallowReactive", 1], {"data": 2}, {"catalogue": 3}, {"premiers": 4}, [5], {"t": 6, "slug": 7}, "Solo", "solo"]
    decoded = decode_nuxt3_payload(raw_nuxt, 0)
    assert decoded["data"]["catalogue"]["premiers"] == [{"t": "Solo", "slug": "solo"}]


def test_madara_and_pizzareader_fr_sources() -> None:
    mc_session = MagicMock()
    mc_session.headers = {}
    mc_session.get.side_effect = [
        _json_resp({"comics": [{"slug": "hero", "title": "Hero", "thumbnail": "/cov.jpg"}]}),
        _json_resp({"comic": {"chapters": [{"volume": 2, "chapter": 12, "url": "/read/hero/fr/ch/12"}]}}),
        _json_resp({"chapter": {"pages": ["https://manga-corporation.com/1.jpg"]}}),
    ]
    mc = MangaCorporationSource(session=mc_session)
    res_mc = mc.search("hero", "fr")
    assert len(res_mc) == 1 and res_mc[0].direct_cover_url == "https://manga-corporation.com/cov.jpg"
    _, chs_mc, _ = mc.load_series(res_mc[0], "fr")
    assert chs_mc[0].volume == "2" and chs_mc[0].chapter == "12"
    assert mc.get_chapter_image_urls(chs_mc[0]) == ["https://manga-corporation.com/1.jpg"]

    ms_session = MagicMock()
    ms_session.headers = {}
    ms_search = (
        '<div class="c-tabs-item__content"><div class="tab-thumb"><img data-src="/c.webp"/></div>'
        '<div class="post-title"><a href="https://manga-scantrad.com/manga/solo/">Solo</a></div></div>'
    )
    ms_series = (
        '<div class="post-title"><h1>Solo</h1></div>'
        '<div class="summary__content"><p>Chasseur.</p></div>'
        '<div class="genres-content"><a>Action</a></div>'
    )
    ms_ajax = (
        '<li class="wp-manga-chapter"><a href="https://manga-scantrad.com/manga/solo/tome-1/">Tome 1</a></li>'
        '<li class="wp-manga-chapter"><a href="https://manga-scantrad.com/manga/solo/chapitre-10/">Chapitre 10</a></li>'
    )
    ms_reader = '<div class="reading-content"><img data-src="https://stockage.manga-scantrad.com/1.webp"/></div>'
    ms_session.get.side_effect = [_html_resp(ms_search), _html_resp(ms_series), _html_resp(ms_reader)]
    ms_session.post.return_value = _html_resp(ms_ajax)

    ms = MangaScantradSource(session=ms_session)
    res_ms = ms.search("solo", "fr")
    assert len(res_ms) == 1 and res_ms[0].title == "Solo"
    m_ms, chs_ms, _ = ms.load_series(res_ms[0], "fr")
    assert m_ms.descriptions["fr"] == "Chasseur."
    assert chs_ms[0].volume == "1" and chs_ms[0].is_volume_bundle
    assert chs_ms[1].chapter == "10" and not chs_ms[1].is_volume_bundle
    assert ms.get_chapter_image_urls(chs_ms[1]) == ["https://stockage.manga-scantrad.com/1.webp"]

    ps = PantheonScanSource(session=MagicMock())
    assert ps.source_id == "pantheonscan" and ps.supports_language("fr")


def test_mangaskai_poseidon_astral_blossom_punkrecordz() -> None:
    import json

    # MangasKai (Nuxt3)
    mk_session = MagicMock()
    mk_session.headers = {}
    cat_nuxt = [
        ["ShallowReactive", 1], {"data": 2}, {"catalogue-q=over": 3}, {"premiers": 4}, [5],
        {"t": 6, "slug": 7, "c": 8}, "Overgeared", "overgeared", "/i/c.webp",
    ]
    ser_nuxt = [
        ["ShallowReactive", 1], {"data": 2}, {"fiche-overgeared": 3}, {"s": 4},
        {"t": 5, "slug": 6, "synopsis": 7, "chapitres": 8, "autres": 9},
        "Overgeared", "overgeared", "VRMMO", [10], "Overgeared Alt",
        {"nom": 11, "slug": 12, "ext": 13}, "Chapitre 1", "chapitre-1", "",
    ]
    ch_nuxt = [
        ["ShallowReactive", 1], {"data": 2}, {"chapitre-overgeared/chapitre-1": 3}, {"pages": 4},
        [5], {"u": 6}, "/api/medias/mangas/1/0001.webp",
    ]
    mk_session.get.side_effect = [
        _html_resp(f'<script id="__NUXT_DATA__">{json.dumps(cat_nuxt)}</script>'),
        _html_resp(f'<script id="__NUXT_DATA__">{json.dumps(ser_nuxt)}</script>'),
        _html_resp(f'<script id="__NUXT_DATA__">{json.dumps(ch_nuxt)}</script>'),
    ]
    mk = MangasKaiSource(session=mk_session)
    res_mk = mk.search("over", "fr")
    assert len(res_mk) == 1 and res_mk[0].direct_cover_url == "https://mangaskai.com/i/c.webp"
    m_mk, chs_mk, _ = mk.load_series(res_mk[0], "fr")
    assert "Overgeared Alt" in m_mk.alt_titles.values() and chs_mk[0].chapter == "1"
    assert mk.get_chapter_image_urls(chs_mk[0]) == ["https://mangaskai.com/api/medias/mangas/1/0001.webp"]

    # PoseidonScans (Next.js RSC)
    po_session = MagicMock()
    po_session.headers = {}
    po_search = '<div class="grid"><a class="block group" href="/serie/solo-sword"><h2>Solo Sword</h2></a></div>'
    po_series = '0:{"chapters":[{"number":2,"isPremium":true},{"number":1,"isPremium":false,"isVolume":false}]}'
    po_reader = '0:{"images":[{"order":1,"originalUrl":"/api/p2.webp"},{"order":0,"originalUrl":"/api/p1.webp"}]}'
    po_session.get.side_effect = [_html_resp(po_search), _html_resp(po_series), _html_resp(po_reader)]
    po = PoseidonScansSource(session=po_session)
    res_po = po.search("solo", "fr")
    assert len(res_po) == 1 and res_po[0].id == "solo-sword"
    _, chs_po, _ = po.load_series(res_po[0], "fr")
    assert [c.chapter for c in chs_po] == ["1"]
    assert po.get_chapter_image_urls(chs_po[0]) == ["https://poseidon-scans.net/api/p1.webp", "https://poseidon-scans.net/api/p2.webp"]

    # AstralManga
    am_session = MagicMock()
    am_session.headers = {}
    am_search = {
        "mangas": [
            {"urlId": "adult-1", "title": "Adult", "isAdult": True},
            {"urlId": "prince-1", "title": "Prince", "isAdult": False, "cover": {"image": {"link": "s3:uploads/cov.png"}}},
        ]
    }
    am_series = '0:{"chapters":[{"id":"ch-uuid","orderId":3,"name":"Debut"}]}'
    am_reader = '0:{"images":[{"orderId":0,"link":"s3:uploads/p1.webp"}]}'
    am_session.get.side_effect = [_json_resp(am_search), _html_resp(am_series), _html_resp(am_reader)]
    am = AstralMangaSource(session=am_session)
    res_am = am.search("prince", "fr", allow_suggestive=False)
    assert len(res_am) == 1 and res_am[0].direct_cover_url == "https://cdn.astral-manga.fr/uploads/cov.png"
    _, chs_am, _ = am.load_series(res_am[0], "fr")
    assert chs_am[0].chapter == "3"
    assert am.get_chapter_image_urls(chs_am[0]) == ["https://cdn.astral-manga.fr/uploads/p1.webp"]

    # BlossomScans
    bl_session = MagicMock()
    bl_session.headers = {}
    bl_search = {"data": [{"slug": "over", "title": "Over", "cover": "/api/c.jpg", "visible": True}]}
    bl_series = {
        "slug": "over",
        "chapters": [
            {"id": "c1", "number": 1, "isPremium": False, "pages": '["https://storage1.blossom-scans.fr/1.jpg"]'},
            {"id": "c2", "number": 2, "isPremium": True, "pages": '["https://storage1.blossom-scans.fr/2.jpg"]'},
        ],
    }
    bl_session.get.side_effect = [_json_resp(bl_search), _json_resp(bl_series)]
    bl = BlossomScansSource(session=bl_session)
    res_bl = bl.search("over", "fr")
    _, chs_bl, _ = bl.load_series(res_bl[0], "fr")
    assert len(chs_bl) == 1 and chs_bl[0].chapter == "1"
    assert bl.get_chapter_image_urls(chs_bl[0]) == ["https://storage1.blossom-scans.fr/1.jpg"]

    # PunkRecordz
    pr_session = MagicMock()
    pr_session.headers = {}
    pr_session.get.side_effect = [
        _json_resp({"items": [{"slug": "naruto", "title": "Naruto", "coverUrl": "/api/c.webp"}]}),
        _json_resp({"manga": {"title": "Naruto"}, "chapters": [{"slug": "1", "number": 1, "pageCount": 2}]}),
        _json_resp({"pages": [{"pageIndex": 1, "url": "https://cdn.ex/2.webp"}, {"pageIndex": 0, "url": "https://cdn.ex/1.webp"}]}),
    ]
    pr = PunkRecordzSource(session=pr_session)
    res_pr = pr.search("naruto", "fr")
    _, chs_pr, _ = pr.load_series(res_pr[0], "fr")
    assert chs_pr[0].chapter == "1" and chs_pr[0].pages == 2
    assert pr.get_chapter_image_urls(chs_pr[0]) == ["https://cdn.ex/1.webp", "https://cdn.ex/2.webp"]


def test_bigsolo_solaris_furyo_dassou_yurei_teamscanr_lanortrad() -> None:
    # BigSolo
    bs_session = MagicMock()
    bs_session.headers = {}
    bs_session.get.side_effect = [
        _json_resp({"series": [{"slug": "tobi", "title": "Tobi", "cover": {"url_hq": "https://cdn.bigsolo.org/c.jpg"}}]}),
        _json_resp({"chapters": {"1": {"volume": "1", "licensed": False, "source": {"id": "x"}, "teams": ["Volcano"]}}}),
        _json_resp({"images": ["https://cdn.bigsolo.org/1.jpg"]}),
    ]
    bs = BigSoloSource(session=bs_session)
    res_bs = bs.search("tobi", "fr")
    _, chs_bs, _ = bs.load_series(res_bs[0], "fr")
    assert chs_bs[0].volume == "1" and chs_bs[0].chapter == "1" and chs_bs[0].scanlation_group == "Volcano"
    assert bs.get_chapter_image_urls(chs_bs[0]) == ["https://cdn.bigsolo.org/1.jpg"]

    # SolarisScans
    sol_session = MagicMock()
    sol_session.headers = {}
    sol_search = '<article><a href="https://solaris-scans.fr/manga/bone/"><h2>Bone</h2></a></article>'
    sol_p1 = (
        '<h1>Bone</h1><div id="swChapterGrid">'
        '<a href="https://solaris-scans.fr/manga/bone/chapitre-2/">Chapitre 2</a></div>'
        '<button data-next-chapters="2">Plus</button>'
    )
    sol_p2 = '<div id="swChapterGrid"><a href="https://solaris-scans.fr/manga/bone/chapitre-1/">Chapitre 1</a></div>'
    sol_reader = '<img data-src="/wp-admin/admin-ajax.php?action=solaris_secure_chapter_page&work=1&chapter=2&page=0"/>'
    sol_session.get.side_effect = [_html_resp(sol_search), _html_resp(sol_p1), _html_resp(sol_p2), _html_resp(sol_reader)]
    sol = SolarisScansSource(session=sol_session)
    res_sol = sol.search("bone", "fr")
    _, chs_sol, _ = sol.load_series(res_sol[0], "fr")
    assert [c.chapter for c in chs_sol] == ["2", "1"]
    assert sol.get_chapter_image_urls(chs_sol[0]) == [
        "https://solaris-scans.fr/wp-admin/admin-ajax.php?action=solaris_secure_chapter_page&work=1&chapter=2&page=0"
    ]

    # FuryoSociety
    fy_session = MagicMock()
    fy_session.headers = {}
    fy_cat = (
        '<div id="fs-tous"><div class="fs-card-body">'
        '<div class="fs-card-img-container"><a href="https://www.furyosociety.com/series/angel/"><img src="/c.png"/></a></div>'
        '<span class="fs-comic-title"><a href="https://www.furyosociety.com/series/angel/">ANGEL</a></span>'
        '</div></div>'
    )
    fy_ser = (
        '<h1 class="fs-comic-title">ANGEL</h1>'
        '<div class="fs-chapter-list"><div class="element"><div class="title">'
        '<a href="https://www.furyosociety.com/read/angel/fr/15/84/" title="Ch 84">Ch 84</a></div></div></div>'
    )
    fy_reader = '<img src="/assets/images/logo.png"/><div class="fs-read"><img id="p1" src="https://www.furyosociety.com/content/comics/1.jpg"/></div>'
    fy_session.get.side_effect = [_html_resp(fy_cat), _html_resp(fy_ser), _html_resp(fy_reader)]
    fy = FuryoSocietySource(session=fy_session)
    res_fy = fy.search("angel", "fr")
    _, chs_fy, _ = fy.load_series(res_fy[0], "fr")
    assert chs_fy[0].volume == "15" and chs_fy[0].chapter == "84"
    assert fy.get_chapter_image_urls(chs_fy[0]) == ["https://www.furyosociety.com/content/comics/1.jpg"]

    # DassouScan
    ds_session = MagicMock()
    ds_session.headers = {}
    ds_cat = '<article class="ap-rel"><a href="https://dassouscan.com/manga/amber"><img class="dsc-cover-img" src="/c.jpg"/></a><a class="ap-rel__title" href="https://dassouscan.com/manga/amber">Amber</a></article>'
    ds_ser = (
        '<h1>Amber</h1>'
        '<div class="dsc-manga-chapter-block chapter--locked"><a class="dsc-manga-chapter-block__title-link" href="/manga/amber/chapitre-2">Chapitre 2</a></div>'
        '<div class="dsc-manga-chapter-block"><a class="dsc-manga-chapter-block__title-link" href="/manga/amber/chapitre-1"><span class="chapter-title">Chapitre 1</span></a></div>'
    )
    ds_reader = '<div id="dsc-chapter-reader-content"><img class="dsc-chapter-strip-img" data-src="https://dassouscan.com/storage/1.jpg"/></div>'
    ds_session.get.side_effect = [_html_resp(ds_cat), _html_resp(ds_ser), _html_resp(ds_reader)]
    ds = DassouScanSource(session=ds_session)
    res_ds = ds.search("amber", "fr")
    _, chs_ds, _ = ds.load_series(res_ds[0], "fr")
    assert [c.chapter for c in chs_ds] == ["1"]
    assert ds.get_chapter_image_urls(chs_ds[0]) == ["https://dassouscan.com/storage/1.jpg"]

    # YureiScan
    yr_session = MagicMock()
    yr_session.headers = {}
    yr_ser = (
        '<h1>Tonikaku</h1>'
        '<a href="/chapter?id=40&chapter_id=1">Premier chapitre</a>'
        '<a href="/chapter?id=40&chapter_id=2">Chapitre 122</a>'
    )
    yr_reader = '<img src="https://yurei-scan.fr/images/manga/tonikaku/1.webp"/>'
    yr_session.get.side_effect = [
        _json_resp([{"id": 40, "title": "Tonikaku", "cover_image": "/c.webp"}]),
        _html_resp(yr_ser),
        _html_resp(yr_reader),
    ]
    yr = YureiScanSource(session=yr_session)
    res_yr = yr.search("tonikaku", "fr")
    _, chs_yr, _ = yr.load_series(res_yr[0], "fr")
    assert [c.chapter for c in chs_yr] == ["122"]
    assert yr.get_chapter_image_urls(chs_yr[0]) == ["https://yurei-scan.fr/images/manga/tonikaku/1.webp"]

    # TeamScanR
    ts_session = MagicMock()
    ts_session.headers = {}
    ts_session.get.side_effect = [
        _json_resp({"among-us": "among.json"}),
        _json_resp({"title": "Among Us", "chapters": {"1": {"volume": "1", "groups": {"ScanR": "/proxy/api/imgchest/chapter/abc"}}}}),
        _json_resp(["https://cdn.imgchest.com/files/1.jpg"]),
    ]
    ts = TeamScanRSource(session=ts_session)
    res_ts = ts.search("among", "fr")
    _, chs_ts, _ = ts.load_series(res_ts[0], "fr")
    assert chs_ts[0].volume == "1" and chs_ts[0].chapter == "1"
    assert ts.get_chapter_image_urls(chs_ts[0]) == ["https://cdn.imgchest.com/files/1.jpg"]

    # LanorTrad
    lt_session = MagicMock()
    lt_session.headers = {}
    lt_series_js = 'window.SERIES = [{ id: "Tougen Anki", title: "Tougen Anki", cover: "images/c.jpg" }];'
    lt_chapters_js = (
        'window.CHAPTERS = (function(){ return expand({"Tougen Anki":{"p":"Chapitres/Chapitre ","c":[["256",2,{"d":"2026-10-17"}]]}}); })();\n'
        'window.CHAPTER_PAGES = {"Tougen Anki": "js/data/pages/Tougen-Anki.js"};'
    )
    lt_pages_js = 'window.CHAPTER_FILES["Tougen Anki"] = {"256":{"f":["001.webp","002.webp"]}};'
    lt_session.get.side_effect = [_html_resp(lt_series_js), _html_resp(lt_chapters_js), _html_resp(lt_pages_js)]
    lt = LanorTradSource(session=lt_session)
    res_lt = lt.search("tougen", "fr")
    _, chs_lt, _ = lt.load_series(res_lt[0], "fr")
    assert chs_lt[0].chapter == "256" and chs_lt[0].pages == 2
    assert lt.get_chapter_image_urls(chs_lt[0]) == [
        "https://lanortrad.com/Manga/Tougen%20Anki/Chapitres/Chapitre%20256/001.webp",
        "https://lanortrad.com/Manga/Tougen%20Anki/Chapitres/Chapitre%20256/002.webp",
    ]


def test_source_manager_and_badge_registry_in_sync() -> None:
    mgr = SourceManager()
    choice_ids = {sid for sid, _ in SOURCE_CHOICES if sid != "auto"}
    assert set(mgr.sources.keys()) == choice_ids
    assert choice_ids.issubset(set(_SOURCE_BADGE_COLORS.keys()))
    fr_sources = {s.source_id for s in mgr.compatible_sources("fr")}
    assert {
        "animesama", "sushiscan", "mangaskai", "scanvf", "lelmanga", "lelscanfr",
        "mangascantrad", "solarisscans", "blossomscans", "bigsolo", "poseidonscans",
        "pantheonscan", "fmteam", "mangacorporation", "furyosociety", "scantradunion",
        "astralmanga", "punkrecordz", "dassouscan", "yureiscan", "teamscanr", "lanortrad",
        "mangadex",
    }.issubset(fr_sources)


def test_source_manager_caches_search_and_skips_redundant_discovery() -> None:
    md_client = MagicMock()
    md_client.find_volume_mapping_and_covers.return_value = ({}, {}, None)
    al_client = MagicMock()
    al_client.fetch_metadata.return_value = None

    mgr = SourceManager(mangadex_client=md_client, anilist_client=al_client)

    s1 = MagicMock()
    s1.source_id = "weebcentral"
    s1.display_name = "WeebCentral (EN)"
    s1.supports_language.side_effect = lambda l: l == "en"
    s1.search.return_value = [MangaInfo(id="wc1", title="Dandadan", source_id="weebcentral", available_languages=["en"])]
    s1.load_series.return_value = (
        MangaInfo(id="wc1", title="Dandadan", source_id="weebcentral"),
        [ChapterInfo(id="c1", volume="1", chapter="1", title="Ch 1", language="en", pages=20, source_id="weebcentral")],
        {},
    )

    s2 = MagicMock()
    s2.source_id = "mangapill"
    s2.display_name = "MangaPill (EN)"
    s2.supports_language.side_effect = lambda l: l == "en"
    s2.search.return_value = []

    mgr.sources = {"weebcentral": s1, "mangapill": s2}

    # Repeated identical search hits cache (0 extra source calls)
    r1, _ = mgr.search("Dandadan", "en", source_id="auto")
    r2, _ = mgr.search("dandadan", "en", source_id="auto")
    assert len(r1) == 1 and len(r2) == 1
    assert s1.search.call_count == 1
    assert s2.search.call_count == 1

    # Opening the manga does NOT re-search s2 for "Dandadan" since it was already searched across all EN sources
    loaded1 = mgr.load_series_enriched(r1[0], "en", use_anilist=False)
    loaded2 = mgr.load_series_enriched(r1[0], "en", use_anilist=False)
    assert loaded1 is loaded2
    assert s2.search.call_count == 1
    assert s1.load_series.call_count == 1


