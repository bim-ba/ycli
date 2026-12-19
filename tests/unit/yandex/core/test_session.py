"""SyncSession / AsyncSession: typed errors, retries by effect, logging, page walking."""

import logging
from http import HTTPMethod

import httpx2
import pytest
from pydantic import SecretStr

from tests.mock_api import MockAPI
from ycli.settings import HTTPConfig
from ycli.yandex.core.auth import OAuthTokenAuth
from ycli.yandex.core.endpoint import (
    ENDPOINT_EXTENSION,
    PAGED_EXTENSION,
    Download,
    Endpoint,
    Paged,
)
from ycli.yandex.core.guard import RequestPlanned
from ycli.yandex.core.pagination import CursorPagination, PageNumberPagination
from ycli.yandex.core.profile import ServiceProfile
from ycli.yandex.core.session import (
    AsyncSession,
    SyncSession,
    connect,
    connect_async,
    default_transport,
)
from ycli.yandex.errors import (
    YandexAuthError,
    YandexClientError,
    YandexConnectionError,
    YandexError,
    YandexNotFoundError,
    YandexRateLimitError,
    YandexServerError,
)

PROFILE = ServiceProfile("https://api.test/v1")
URL = "https://api.test/v1/items"


def _session(api: MockAPI, retries: int = 2, max_pages: int = 1000):
    return connect(
        PROFILE,
        auth=OAuthTokenAuth(SecretStr("y0_secret")),
        organization_id="org",
        http=HTTPConfig(retries=retries, max_pages=max_pages),
        transport=api.transport(),
    )


def _listing() -> Paged[list[int], int]:
    return Paged(
        Endpoint(HTTPMethod.GET, "items", list[int]), PageNumberPagination(page_size=2), list
    )


def test_send_applies_base_url_auth_and_org_header():
    api = MockAPI()
    api.add("GET", URL, json=[1])
    assert _session(api).send(Endpoint(HTTPMethod.GET, "items", list[int])) == [1]
    request = api.calls[0]
    assert request.headers["Authorization"] == "OAuth y0_secret"
    assert request.headers["X-Org-Id"] == "org"


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, YandexAuthError), (404, YandexNotFoundError), (500, YandexServerError)],
)
def test_non_2xx_raises_the_typed_error_with_the_api_message(status, error):
    api = MockAPI()
    api.add("GET", URL, json={"errorMessages": ["Nope."]}, status=status)
    with pytest.raises(error, match=r"Nope\."):
        _session(api, retries=0).send(Endpoint(HTTPMethod.GET, "items"))


def test_a_5xx_is_retried_for_a_read():
    api = MockAPI()
    api.add("GET", URL, status=503)
    api.add("GET", URL, json=[1])
    assert _session(api).send(Endpoint(HTTPMethod.GET, "items", list[int])) == [1]
    assert len(api.calls) == 2


def test_a_5xx_is_not_retried_for_a_create():
    api = MockAPI()
    api.add("POST", URL, status=503)
    with pytest.raises(YandexServerError):
        _session(api).send(Endpoint(HTTPMethod.POST, "items"))
    assert len(api.calls) == 1


def test_a_429_is_retried_even_for_a_create_and_reads_retry_after(caplog):
    api = MockAPI()
    api.add("POST", URL, status=429, headers={"Retry-After": "0"})
    api.add("POST", URL, status=429, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"})
    api.add("POST", URL, json={"id": 1})
    caplog.set_level(logging.INFO, logger="ycli.http")
    assert _session(api).send(Endpoint(HTTPMethod.POST, "items", dict)) == {"id": 1}
    assert len(api.calls) == 3
    assert "retrying POST https://api.test/v1/items (attempt 2 of 3)" in caplog.text


def test_retries_run_out():
    api = MockAPI()
    api.add("GET", URL, status=429, headers={"Retry-After": "0"})
    with pytest.raises(YandexRateLimitError) as caught:
        _session(api, retries=1).send(Endpoint(HTTPMethod.GET, "items"))
    assert caught.value.retry_after == 0.0
    assert len(api.calls) == 2


def _drop(request: httpx2.Request) -> httpx2.Response:
    raise httpx2.ConnectError("connection refused", request=request)


def test_a_lost_connection_is_a_typed_error():
    session = connect(
        PROFILE, auth=OAuthTokenAuth(SecretStr("t")), transport=httpx2.MockTransport(_drop)
    )
    with pytest.raises(YandexConnectionError, match="connection refused"):
        session.send(Endpoint(HTTPMethod.GET, "items"))


def test_a_path_that_leaves_its_endpoint_is_never_sent():
    api = MockAPI()
    with pytest.raises(YandexClientError, match="leaves its endpoint"):
        _session(api).send(Endpoint(HTTPMethod.PATCH, "items/..%2Fqueues%2FDE", json={}))
    assert api.calls == []


def _redirect_loop(request: httpx2.Request) -> httpx2.Response:
    return httpx2.Response(302, headers={"Location": str(request.url)})


def test_a_redirect_loop_is_a_typed_error():
    session = connect(
        PROFILE,
        auth=OAuthTokenAuth(SecretStr("t")),
        transport=httpx2.MockTransport(_redirect_loop),
    )
    with pytest.raises(YandexConnectionError, match="TooManyRedirects"):
        session.send(Endpoint(HTTPMethod.GET, "items"))


def test_each_request_is_logged_without_secrets(caplog):
    api = MockAPI()
    api.add("GET", URL, json=[])
    caplog.set_level(logging.INFO, logger="ycli.http")
    _session(api).send(Endpoint(HTTPMethod.GET, "items"))
    assert "GET https://api.test/v1/items -> 200" in caplog.text
    assert "y0_secret" not in caplog.text


def test_iterate_walks_pages_until_a_short_one():
    api = MockAPI()
    api.add("GET", URL, json=[1, 2])
    api.add("GET", URL, json=[3])
    assert list(_session(api).iterate(_listing())) == [1, 2, 3]


def test_every_page_carries_its_endpoint_and_its_listing():
    api = MockAPI()
    api.add("GET", URL, json=[1, 2])
    api.add("GET", URL, json=[3])
    listing = _listing()
    assert list(_session(api).iterate(listing)) == [1, 2, 3]
    first, second = api.calls
    assert first.extensions[ENDPOINT_EXTENSION] is listing.endpoint
    assert second.extensions[ENDPOINT_EXTENSION] is listing.endpoint
    assert first.extensions[PAGED_EXTENSION] is second.extensions[PAGED_EXTENSION] is listing


def test_iterate_stops_on_an_empty_page():
    api = MockAPI()
    api.add("GET", URL, json=[])
    assert list(_session(api).iterate(_listing())) == []


def test_an_empty_page_ends_a_listing_even_when_it_names_a_next_one():
    """No service of ycli answers an empty page that is not the last (measured, see ``iterate``)."""
    api = MockAPI()
    api.add("GET", URL, json={"items": [], "next": "c2"})
    paged = Paged(
        Endpoint(HTTPMethod.GET, "items", dict),
        CursorPagination(cursor_of=lambda response: response.json()["next"]),
        lambda page: page["items"],
    )
    assert list(_session(api).iterate(paged)) == []
    assert len(api.calls) == 1


def test_iterate_stops_after_max_pages(caplog):
    api = MockAPI()
    api.add("GET", URL, json=[1, 2])  # every page is full, so the walk never ends by itself
    assert list(_session(api, max_pages=3).iterate(_listing())) == [1, 2] * 3
    assert "stopped after 3 pages" in caplog.text


@pytest.mark.parametrize(("limit", "fetched"), [(1, 1), (2, 1), (3, 2)])
def test_a_limit_that_leaves_items_is_said_by_the_listing_and_not_by_the_log(
    caplog, limit, fetched
):
    api = MockAPI()
    api.add("GET", URL, json=[1, 2])
    listing = _session(api).iterate(_listing(), limit=limit)
    assert list(listing) == [1, 2, 1][:limit]
    assert len(api.calls) == fetched
    # One place says a listing stopped short: the listing itself.
    assert listing.truncated and listing.next and "stopped at" not in caplog.text


def test_a_listing_that_ends_at_its_limit_is_not_truncated():
    api = MockAPI()
    api.add("GET", URL, json=[1])
    listing = _session(api).iterate(_listing(), limit=1)
    assert list(listing) == [1] and not listing.truncated and listing.next is None


def test_close_closes_the_client():
    session = _session(MockAPI())
    session.close()
    assert session._client.is_closed


async def test_async_session_mirrors_the_sync_contract(caplog):
    api = MockAPI()
    api.add("GET", URL, status=503)
    api.add("GET", URL, json=[1, 2])
    api.add("GET", URL, json=[3])
    session = connect_async(
        PROFILE,
        auth=OAuthTokenAuth(SecretStr("t")),
        http=HTTPConfig(retries=1),
        transport=api.transport(),
    )
    assert await session.send(Endpoint(HTTPMethod.GET, "items", list[int])) == [1, 2]
    assert [item async for item in session.iterate(_listing())] == [3]
    with pytest.raises(YandexServerError):
        api.add("GET", f"{URL}/broken", status=500)
        await session.send(Endpoint(HTTPMethod.GET, "items/broken"))
    await session.aclose()


async def test_async_iterate_limits_and_page_cap(caplog):
    api = MockAPI()
    api.add("GET", URL, json=[1, 2])
    session = connect_async(
        PROFILE,
        auth=OAuthTokenAuth(SecretStr("t")),
        http=HTTPConfig(max_pages=1),
        transport=api.transport(),
    )
    assert [item async for item in session.iterate(_listing(), limit=1)] == [1]
    assert [item async for item in session.iterate(_listing())] == [1, 2]
    assert "stopped after 1 pages" in caplog.text


async def test_async_path_that_leaves_its_endpoint_is_never_sent():
    api = MockAPI()
    session = connect_async(PROFILE, auth=OAuthTokenAuth(SecretStr("t")), transport=api.transport())
    with pytest.raises(YandexClientError):
        await session.send(Endpoint(HTTPMethod.DELETE, "items/..%2Fqueues%2FDE"))
    assert api.calls == []


async def test_async_lost_connection_is_typed():
    session = connect_async(
        PROFILE, auth=OAuthTokenAuth(SecretStr("t")), transport=httpx2.MockTransport(_drop)
    )
    with pytest.raises(YandexConnectionError):
        await session.send(Endpoint(HTTPMethod.GET, "items"))


def test_the_default_transport_is_httpx2s_own():
    """Bound at import, before the autouse fixture swaps the seam for an offline one."""
    assert default_transport() is None


def test_the_retry_policy_waits_as_long_as_retry_after_says():
    from ycli.yandex.core.session import _retry_policy

    decide = _retry_policy(idempotent=False, max_retry_after_seconds=10.0)
    assert decide(YandexRateLimitError("slow down", retry_after=7.0)) == 7.0
    assert decide(YandexRateLimitError("slow down", retry_after=11.0)) is False
    assert decide(YandexRateLimitError("slow down")) is True
    assert decide(YandexServerError("boom")) is False
    assert (
        _retry_policy(idempotent=True, max_retry_after_seconds=10.0)(YandexServerError("boom"))
        is True
    )


def test_a_redirect_is_followed():
    api = MockAPI()
    api.add("GET", f"{URL}/OLD-1", status=301, headers={"Location": f"{URL}/NEW-1"})
    api.add("GET", f"{URL}/NEW-1", json={"key": "NEW-1"})
    assert _session(api).send(Endpoint(HTTPMethod.GET, "items/OLD-1", dict)) == {"key": "NEW-1"}


def test_a_retry_after_beyond_the_cap_fails_fast():
    api = MockAPI()
    api.add("GET", URL, status=429, headers={"Retry-After": "86400"})
    with pytest.raises(YandexRateLimitError) as caught:
        _session(api).send(Endpoint(HTTPMethod.GET, "items"))
    assert caught.value.retry_after == 86400.0
    assert len(api.calls) == 1


@pytest.mark.parametrize("value", ["-1", "nan", "inf", "Wed, 21 Oct 2026 07:28:00 GMT"])
def test_a_retry_after_that_is_not_a_delay_is_ignored(value):
    api = MockAPI()
    api.add("GET", URL, status=429, headers={"Retry-After": value})
    api.add("GET", URL, json=[1])
    assert _session(api).send(Endpoint(HTTPMethod.GET, "items", list[int])) == [1]


def test_secret_query_parameters_are_masked_in_logs_and_errors(caplog):
    api = MockAPI()
    api.add("GET", URL, status=404, json={"message": "nope"})
    caplog.set_level(logging.INFO, logger="ycli.http")
    endpoint = Endpoint(HTTPMethod.GET, "items", params={"apikey": "TOPSECRET", "lang": "ru"})
    with pytest.raises(YandexNotFoundError) as caught:
        _session(api).send(endpoint)
    assert "TOPSECRET" not in str(caught.value)
    assert "TOPSECRET" not in (caught.value.url or "")
    assert "TOPSECRET" not in caplog.text
    assert "lang=ru" in caplog.text


def test_connect_async_uses_the_transport_seam():
    session = connect_async(PROFILE, auth=OAuthTokenAuth(SecretStr("t")))
    assert isinstance(session._client._transport, httpx2.MockTransport)


def test_an_endpoint_can_take_a_redirect_instead_of_following_it():
    api = MockAPI()
    api.add("GET", URL, status=302, headers={"Location": "https://files.test/export.csv"})
    endpoint = Endpoint(
        HTTPMethod.GET,
        "items",
        parser=lambda response: response.is_redirect,
        follow_redirects=False,
    )
    assert _session(api).send(endpoint) is True
    assert len(api.calls) == 1


async def test_async_send_can_take_a_redirect_too():
    api = MockAPI()
    api.add("GET", URL, status=302, headers={"Location": "https://files.test/export.csv"})
    session = connect_async(PROFILE, auth=OAuthTokenAuth(SecretStr("t")), transport=api.transport())
    endpoint = Endpoint(
        HTTPMethod.GET,
        "items",
        parser=lambda response: response.status_code,
        follow_redirects=False,
    )
    assert await session.send(endpoint) == 302
    await session.aclose()


@pytest.mark.parametrize(
    ("status", "headers"),
    [(304, {}), (302, {}), (300, {"Location": "https://files.test/x"})],
)
def test_a_3xx_that_is_not_an_unfollowed_redirect_is_an_error(status, headers):
    api = MockAPI()
    api.add("DELETE", URL, status=status, headers=headers)
    api.add("GET", "https://files.test/x", status=300)
    with pytest.raises(YandexClientError):
        _session(api, retries=0).send(Endpoint(HTTPMethod.DELETE, "items"))


# --- before_send: one call per endpoint, ahead of the first attempt -------------------------------


class _Hook:
    """Records each call and what the API had been sent by then."""

    def __init__(self, api: MockAPI, *, refuse: bool = False) -> None:
        self.api = api
        self.refuse = refuse
        self.calls: list[tuple[str, httpx2.Request, int]] = []

    def __call__(self, effect: str, request: httpx2.Request) -> None:
        self.calls.append((effect, request, len(self.api.calls)))
        if self.refuse:
            raise RuntimeError("refused by the hook")


def _hooked(api: MockAPI, hook: _Hook, retries: int = 2):
    return connect(
        PROFILE,
        auth=OAuthTokenAuth(SecretStr("t")),
        http=HTTPConfig(retries=retries),
        transport=api.transport(),
        before_send=hook,
    )


def test_the_hook_sees_the_effect_and_the_request_before_anything_is_sent():
    api = MockAPI()
    api.add("DELETE", f"{URL}/7", status=204)
    hook = _Hook(api)
    _hooked(api, hook).send(Endpoint(HTTPMethod.DELETE, "items/7"))
    [(effect, request, sent_before)] = hook.calls
    assert (effect, request.method, str(request.url), sent_before) == (
        "destructive",
        "DELETE",
        f"{URL}/7",
        0,
    )


def test_a_hook_that_raises_stops_the_request():
    api = MockAPI()
    hook = _Hook(api, refuse=True)
    with pytest.raises(RuntimeError, match="refused"):
        _hooked(api, hook).send(Endpoint(HTTPMethod.POST, "items"))
    assert api.calls == []


def test_the_hook_runs_once_however_many_attempts_follow():
    api = MockAPI()
    api.add("GET", URL, status=503)
    api.add("GET", URL, json=[1])
    hook = _Hook(api)
    assert _hooked(api, hook).send(Endpoint(HTTPMethod.GET, "items", list[int])) == [1]
    assert len(api.calls) == 2
    assert len(hook.calls) == 1


def test_the_hook_runs_once_for_a_listing_not_per_page():
    api = MockAPI()
    api.add("GET", URL, json=[1, 2])
    api.add("GET", URL, json=[3])
    hook = _Hook(api)
    assert list(_hooked(api, hook).iterate(_listing())) == [1, 2, 3]
    assert len(api.calls) == 2
    assert [(effect, sent) for effect, _, sent in hook.calls] == [("read", 0)]


async def test_the_async_session_calls_the_hook_the_same_way():
    api = MockAPI()
    api.add("DELETE", f"{URL}/7", status=204)
    api.add("GET", URL, json=[1, 2])
    api.add("GET", URL, json=[3])
    hook = _Hook(api)
    session = connect_async(
        PROFILE, auth=OAuthTokenAuth(SecretStr("t")), transport=api.transport(), before_send=hook
    )
    await session.send(Endpoint(HTTPMethod.DELETE, "items/7"))
    assert [item async for item in session.iterate(_listing())] == [1, 2, 3]
    assert [(effect, sent) for effect, _, sent in hook.calls] == [("destructive", 0), ("read", 1)]
    await session.aclose()


async def test_an_async_hook_that_raises_stops_the_request():
    api = MockAPI()
    session = connect_async(
        PROFILE,
        auth=OAuthTokenAuth(SecretStr("t")),
        transport=api.transport(),
        before_send=_Hook(api, refuse=True),
    )
    with pytest.raises(RuntimeError, match="refused"):
        await session.send(Endpoint(HTTPMethod.POST, "items"))
    assert api.calls == []


def test_shown_masks_a_secret_query_parameter():
    from ycli.yandex.core.session import shown

    url = httpx2.URL("https://api.test/v1/items?apikey=hunter2&q=1")
    assert str(shown(url)) == "https://api.test/v1/items?apikey=%2A%2A%2A&q=1"


@pytest.mark.parametrize("organization", ["7", "X-Org-Id:7", "X Org: 7", ": 7"])
def test_a_session_is_given_its_organization_as_a_header_and_an_id_or_not_at_all(organization):
    """What `connect` builds; given by hand in another form, it is refused here, not at a token."""
    client = httpx2.Client(base_url="https://api.test/v1/")
    with pytest.raises(ValueError, match="the organization of a session is `Name: id`"):
        SyncSession(client, organization=organization)
    with pytest.raises(ValueError, match="the organization of a session is `Name: id`"):
        AsyncSession(httpx2.AsyncClient(), organization=organization)
    assert SyncSession(client, organization="X-Org-Id: o 7/x")  # any id, under a header's name
    assert SyncSession(client)  # a service that names none


async def test_an_asynchronous_session_takes_the_same_options():
    api = MockAPI()
    api.add("DELETE", f"{URL}/1", status=204)
    api.add("GET", URL, json=[1])
    session = connect_async(
        PROFILE,
        auth=OAuthTokenAuth(SecretStr("t")),
        http=HTTPConfig(retries=1),
        transport=api.transport(),
    )
    view = session.with_options(timeout_seconds=5, retries=0, dry_run=True)
    assert view._client is session._client and (view._attempts, session._attempts) == (1, 2)
    with pytest.raises(RequestPlanned):
        await view.send(Endpoint(HTTPMethod.DELETE, "items/1"))
    await view.send(Endpoint(HTTPMethod.GET, "items", list[int]))
    assert [call.method for call in api.calls] == ["GET"]
    assert api.calls[0].extensions["timeout"]["connect"] == 5
    await session.aclose()


def test_a_byte_range_asks_a_download_for_those_bytes_only():
    api = MockAPI()
    part = {"Content-Range": "bytes 2-4/9"}
    api.add("GET", f"{URL}/file", status=206, content=b"cde", headers=part)
    api.add("GET", URL, json=[1])
    view = _session(api).with_options(byte_range=(2, 4))
    sent = view.send(Endpoint(HTTPMethod.GET, "items/file", bytes))
    view.send(Endpoint(HTTPMethod.GET, "items", list[int]))  # not a download: sent as it is
    assert isinstance(sent, Download)
    assert (sent, sent.start, sent.total) == (b"cde", 2, 9)
    assert [call.headers.get("Range") for call in api.calls] == ["bytes=2-4", None]


async def test_an_asynchronous_session_asks_for_a_byte_range_too():
    api = MockAPI()
    part = {"Content-Range": "bytes 2-4/*"}
    api.add("GET", f"{URL}/file", status=206, content=b"cde", headers=part)
    session = connect_async(PROFILE, auth=OAuthTokenAuth(SecretStr("t")), transport=api.transport())
    view = session.with_options(byte_range=(2, 4))
    sent = await view.send(Endpoint(HTTPMethod.GET, "items/file", bytes))
    assert isinstance(sent, Download)
    assert (sent.start, sent.total) == (2, 5)  # a size the server does not know: what came ends it
    assert api.calls[0].headers["Range"] == "bytes=2-4"
    await session.aclose()


@pytest.mark.parametrize("byte_range", [(-1, 3), (5, 4)])
def test_a_byte_range_counts_from_0_up(byte_range):
    with pytest.raises(ValueError, match="byte_range must count from 0 up"):
        _session(MockAPI()).with_options(byte_range=byte_range)


def test_a_range_nothing_in_the_file_satisfies_is_asked_again_whole():
    """An empty file, or a part past its end: ``416``, so the download is sent without a range."""
    api = MockAPI()
    api.add("GET", f"{URL}/file", status=416)
    api.add("GET", f"{URL}/file", content=b"whole")
    sent = (
        _session(api)
        .with_options(byte_range=(5, 9))
        .send(Endpoint(HTTPMethod.GET, "items/file", bytes))
    )
    assert sent == b"whole"
    assert [call.headers.get("Range") for call in api.calls] == ["bytes=5-9", None]


async def test_an_asynchronous_session_asks_again_whole_too():
    api = MockAPI()
    api.add("GET", f"{URL}/file", status=416)
    api.add("GET", f"{URL}/file", content=b"whole")
    session = connect_async(PROFILE, auth=OAuthTokenAuth(SecretStr("t")), transport=api.transport())
    view = session.with_options(byte_range=(5, 9))
    assert await view.send(Endpoint(HTTPMethod.GET, "items/file", bytes)) == b"whole"
    assert [call.headers.get("Range") for call in api.calls] == ["bytes=5-9", None]
    await session.aclose()


@pytest.mark.parametrize(
    ("byte_range", "path", "answer"),
    [
        (None, "items/file", bytes),  # a download that asked for no range
        ((5, 9), "items", list[int]),  # a read, which a range does not touch
    ],
)
def test_a_416_is_the_apis_answer_where_no_range_was_asked(byte_range, path, answer):
    """Only a download that asked for a range is asked again; any other 416 is the API's."""
    api = MockAPI()
    api.add("GET", f"https://api.test/v1/{path}", status=416)
    view = _session(api).with_options(byte_range=byte_range)
    with pytest.raises(YandexError):
        view.send(Endpoint(HTTPMethod.GET, path, answer))
    assert len(api.calls) == 1


async def test_an_asynchronous_416_without_a_range_is_an_error():
    api = MockAPI()
    api.add("GET", f"{URL}/file", status=416)
    session = connect_async(PROFILE, auth=OAuthTokenAuth(SecretStr("t")), transport=api.transport())
    with pytest.raises(YandexError):
        await session.send(Endpoint(HTTPMethod.GET, "items/file", bytes))
    assert len(api.calls) == 1
    await session.aclose()
