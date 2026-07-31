"""SAML 2.0 SSO helpers built on the optional ``python3-saml`` package.

``python3-saml`` (and its native ``xmlsec`` dependency) is an optional runtime
dependency: it is imported lazily inside :func:`import_saml_auth` so the API
runs fine without it. When it is missing, :class:`SamlNotAvailable` is raised
and the SSO endpoints answer 503 with a clear message.
"""
from __future__ import annotations

from typing import Any

from fastapi import Request

from app.models.saml import SamlConfig


class SamlError(Exception):
    """Base class for SAML SSO failures."""


class SamlNotAvailable(SamlError):
    """The python3-saml package (or its xmlsec binding) is not installed."""


class SamlResponseError(SamlError):
    """The IdP response failed validation or was not authenticated."""


def import_saml_auth() -> type:
    """Return ``OneLogin_Saml2_Auth`` or raise :class:`SamlNotAvailable`."""
    try:
        from onelogin.saml2.auth import OneLogin_Saml2_Auth
    except ImportError as exc:
        raise SamlNotAvailable(
            "SAML SSO requires the optional 'python3-saml' package "
            "(with the xmlsec native library); it is not installed on this server"
        ) from exc
    return OneLogin_Saml2_Auth


async def prepare_saml_request(request: Request) -> dict[str, Any]:
    """Translate a Starlette request into python3-saml's request dict."""
    url = request.url
    form = await request.form() if request.method == "POST" else {}
    return {
        "https": "on" if url.scheme == "https" else "off",
        "http_host": url.netloc,
        "server_port": url.port or (443 if url.scheme == "https" else 80),
        "script_name": url.path,
        "get_data": dict(request.query_params),
        "post_data": dict(form),
    }


def saml_settings(config: SamlConfig) -> dict[str, Any]:
    """Build the python3-saml settings dict from a stored configuration."""
    idp: dict[str, Any] = {
        "entityId": config.idp_entity_id,
        "singleSignOnService": {"url": config.idp_sso_url, "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect"},
        "x509cert": config.idp_x509_cert,
    }
    if config.idp_slo_url:
        idp["singleLogoutService"] = {
            "url": config.idp_slo_url,
            "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect",
        }
    return {
        "strict": True,
        "debug": False,
        "sp": {
            "entityId": config.sp_entity_id,
            "assertionConsumerService": {
                "url": config.sp_acs_url,
                "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST",
            },
            "NameIDFormat": "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress",
        },
        "idp": idp,
    }


async def build_auth(config: SamlConfig, request: Request) -> Any:
    """Instantiate ``OneLogin_Saml2_Auth`` for the given org config + request."""
    auth_cls = import_saml_auth()
    return auth_cls(await prepare_saml_request(request), saml_settings(config))


def sp_metadata(config: SamlConfig, request: Request) -> str:
    """Return the SP metadata XML document for this configuration."""
    import_saml_auth()  # ensures the optional dependency is present
    try:
        from onelogin.saml2.settings import OneLogin_Saml2_Settings
    except ImportError as exc:
        raise SamlNotAvailable(
            "SAML SSO requires the optional 'python3-saml' package "
            "(with the xmlsec native library); it is not installed on this server"
        ) from exc

    settings = OneLogin_Saml2_Settings(saml_settings(config), sp_validation_only=True)
    metadata = settings.get_sp_metadata()
    errors = settings.validate_metadata(metadata)
    if errors:
        raise SamlError(f"generated SP metadata is invalid: {', '.join(errors)}")
    return metadata


_EMAIL_ATTRIBUTE_KEYS = (
    "email",
    "mail",
    "User.email",
    "emailAddress",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
)
_FIRST_NAME_KEYS = ("first_name", "givenName", "FirstName", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/givenname")
_LAST_NAME_KEYS = ("last_name", "surname", "sn", "LastName", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/surname")
_FULL_NAME_KEYS = ("full_name", "displayName", "name", "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name")


def _first_value(attributes: dict[str, list[str]], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        values = attributes.get(key)
        if values:
            return values[0]
    return None


def extract_identity(auth: Any) -> tuple[str, str, str]:
    """Pull ``(name_id, email, full_name)`` out of a processed SAML auth."""
    name_id: str = auth.get_nameid() or ""
    attributes: dict[str, list[str]] = auth.get_attributes() or {}
    email = _first_value(attributes, _EMAIL_ATTRIBUTE_KEYS)
    if not email and "@" in name_id:
        email = name_id
    full_name = _first_value(attributes, _FULL_NAME_KEYS)
    if not full_name:
        first = _first_value(attributes, _FIRST_NAME_KEYS)
        last = _first_value(attributes, _LAST_NAME_KEYS)
        full_name = " ".join(part for part in (first, last) if part)
    if not name_id:
        raise SamlResponseError("SAML response did not contain a NameID")
    if not email:
        raise SamlResponseError("SAML response did not contain an email attribute")
    return name_id, email, full_name or email.split("@", 1)[0]
