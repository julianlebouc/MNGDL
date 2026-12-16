"""Mocked unit tests for MangaDexClient and AniListClient."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from mngdl.anilist_client import AniListClient
from mngdl.mangadex_client import MangaDexClient, MangaDexError


def _mock_response(status_code: int = 200, json_data: Any = None, headers: dict[str, str] | None = None) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = headers or {}
    resp.json.return_value = json_data
    resp.raise_for_status.return_value = None
    return resp


def test_mangadex_search_and_feed_pagination() -> None:
    session = MagicMock()
    session.headers = {}

    search_payload = {
        "data": [
            {
                "id": "manga-1",
                "attributes": {
                    "title": {"en": "Test Manga"},
                    "altTitles": [{"fr": "Manga Test"}],
                    "description": {"fr": "Résumé FR"},
                    "status": "ongoing",
                    "year": 2022,
                    "contentRating": "safe",
                    "availableTranslatedLanguages": ["fr", "en"],
                    "links": {"al": "99999"},
                    "tags": [{"attributes": {"name": {"en": "Action"}}}],
                },
                "relationships": [
                    {"type": "author", "attributes": {"name": "Author A"}},
                    {"type": "cover_art", "attributes": {"fileName": "cov.jpg"}},
                ],
            }
        ]
    }
    feed_page_1 = {
        "total": 2,
        "data": [
            {
                "id": "ch-1",
                "attributes": {"volume": "1", "chapter": "1", "title": "Start", "translatedLanguage": "fr", "pages": 20},
                "relationships": [{"type": "scanlation_group", "attributes": {"name": "TeamFR"}}],
            }
        ],
    }
    feed_page_2 = {
        "total": 2,
        "data": [
            {
                "id": "ch-2",
                "attributes": {"volume": "1", "chapter": "2", "title": "Next", "translatedLanguage": "fr", "pages": 18},
                "relationships": [{"type": "scanlation_group", "attributes": {"name": "TeamFR"}}],
            }
        ],
    }

    session.get.side_effect = [
        _mock_response(200, search_payload),
        _mock_response(200, feed_page_1),
        _mock_response(200, feed_page_2),
    ]

    client = MangaDexClient(session=session, min_request_interval=0.0)
    results = client.search_manga("Test", language="fr")
    assert len(results) == 1
    assert results[0].preferred_title("fr") == "Manga Test"
    assert results[0].anilist_id == 99999
    assert results[0].authors == ["Author A"]

    chapters = client.get_manga_feed("manga-1", language="fr")
    assert len(chapters) == 2
    assert [c.id for c in chapters] == ["ch-1", "ch-2"]


def test_mangadex_rejects_non_https_urls() -> None:
    session = MagicMock()
    session.headers = {}
    session.get.return_value = _mock_response(
        200,
        {"baseUrl": "http://insecure.example.com", "chapter": {"hash": "abc", "data": ["1.jpg"]}},
    )
    client = MangaDexClient(session=session, min_request_interval=0.0)
    with pytest.raises(MangaDexError):
        client.get_chapter_image_urls("ch-1")

    with pytest.raises(MangaDexError):
        client.download_bytes("http://insecure.example.com/1.jpg")


def test_anilist_client_by_id_and_cache() -> None:
    session = MagicMock()
    session.headers = {}
    session.post.return_value = _mock_response(
        200,
        {
            "data": {
                "Media": {
                    "id": 105778,
                    "siteUrl": "https://anilist.co/manga/105778",
                    "title": {"romaji": "Chainsaw Man", "english": "Chainsaw Man", "native": "チェンソーマン"},
                    "description": "Synopsis",
                    "volumes": 11,
                    "chapters": 97,
                    "startDate": {"year": 2018, "month": 12, "day": 3},
                    "genres": ["Action"],
                    "tags": [{"name": "Demons", "rank": 90, "isMediaSpoiler": False}],
                    "averageScore": 86,
                    "coverImage": {"extraLarge": "https://example.com/al.jpg"},
                    "staff": {"edges": [{"role": "Story & Art", "node": {"name": {"full": "Tatsuki Fujimoto"}}}]},
                }
            }
        },
    )

    client = AniListClient(session=session)
    meta1 = client.fetch_metadata(anilist_id=105778, title="Chainsaw Man")
    meta2 = client.fetch_metadata(anilist_id=105778, title="Chainsaw Man")
    assert meta1 is not None
    assert meta1 is meta2
    assert session.post.call_count == 1
    assert meta1.writers == ["Tatsuki Fujimoto"]
    assert meta1.artists == ["Tatsuki Fujimoto"]
    assert meta1.total_volumes == 11


def test_mangadex_mapping_and_covers_are_cached() -> None:
    session = MagicMock()
    session.headers = {}

    agg_payload = {"volumes": {"1": {"volume": "1", "chapters": {"1": {"chapter": "1"}}}}}
    cov_payload = {
        "total": 1,
        "data": [{"attributes": {"fileName": "v1.jpg", "volume": "1", "locale": "en"}}],
    }
    session.get.side_effect = [_mock_response(200, agg_payload), _mock_response(200, cov_payload)]

    client = MangaDexClient(session=session, min_request_interval=0.0)
    m1 = client.get_aggregate_mapping("manga-1")
    m2 = client.get_aggregate_mapping("manga-1")
    c1 = client.get_manga_covers("manga-1")
    c2 = client.get_manga_covers("manga-1")

    assert m1 == {"1": "1"} and m2 == {"1": "1"}
    assert list(c1.keys()) == ["1"] and list(c2.keys()) == ["1"]
    assert session.get.call_count == 2


def test_mangadex_get_popular_page_pagination_and_cache() -> None:
    session = MagicMock()
    session.headers = {}
    pop_payload = {
        "total": 40,
        "data": [
            {
                "id": "m-1",
                "attributes": {"title": {"en": "Popular One"}, "availableTranslatedLanguages": ["en"]},
                "relationships": [],
            }
        ],
    }
    session.get.return_value = _mock_response(200, pop_payload)

    client = MangaDexClient(session=session, min_request_interval=0.0)
    items1, has_more1 = client.get_popular_page(language="en", allow_suggestive=True, limit=18, offset=0)
    items2, has_more2 = client.get_popular_page(language="en", allow_suggestive=True, limit=18, offset=0)

    assert len(items1) == 1 and items1[0].title == "Popular One"
    assert has_more1 is True and has_more2 is True and items2[0].id == "m-1"
    assert session.get.call_count == 1
