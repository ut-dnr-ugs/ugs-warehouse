"""Comment authorization: only IAP's signed JWT is an identity (IAP already limits the service to the
review group); anything else is a 401."""
import pytest
from fastapi import HTTPException

from ugs_warehouse import comments, iap


class _Req:
    def __init__(self, headers):
        self.headers = headers


class _IapReq(_Req):
    """An IAP-gated request: carries IAP's signed JWT."""
    def __init__(self, token):
        super().__init__({iap.JWT_HEADER: token})


@pytest.fixture(autouse=True)
def _install_iap(monkeypatch, fake_iap):
    fake_iap.install(monkeypatch, iap)


def test_iap_identity_is_the_author(fake_iap):
    req = _IapReq(fake_iap.token("reviewer@utah.gov"))
    assert comments._author(req) == "reviewer@utah.gov"


def test_forged_iap_email_header_is_not_an_identity():
    # Anyone can send the plain header; only IAP's signed JWT counts.
    req = _Req({"x-goog-authenticated-user-email": "accounts.google.com:reviewer@utah.gov"})
    with pytest.raises(HTTPException) as e:
        comments._author(req)
    assert e.value.status_code == 401


def test_iap_token_for_wrong_audience_issuer_or_expired_is_rejected(fake_iap, rejected_token_kwargs):
    req = _IapReq(fake_iap.token("reviewer@utah.gov", **rejected_token_kwargs))
    with pytest.raises(HTTPException) as e:
        comments._author(req)
    assert e.value.status_code == 401


def test_iap_token_signed_by_another_key_is_rejected(other_iap):
    req = _IapReq(other_iap.token("reviewer@utah.gov"))
    with pytest.raises(HTTPException) as e:
        comments._author(req)
    assert e.value.status_code == 401


def test_bearer_token_is_not_an_identity():
    with pytest.raises(HTTPException) as e:
        comments._author(_Req({"authorization": "Bearer some.firebase.token"}))
    assert e.value.status_code == 401


def test_unauthenticated_is_401():
    class _NoAuth:
        headers = {}
    with pytest.raises(HTTPException) as e:
        comments._author(_NoAuth())
    assert e.value.status_code == 401
