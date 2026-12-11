"""Small server-side client for private Supabase Storage buckets."""

import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import Request, urlopen

from flask import current_app


class StorageServiceError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


def storage_configured() -> bool:
    return bool(
        current_app.config.get("SUPABASE_URL")
        and current_app.config.get("SUPABASE_SERVICE_ROLE_KEY")
    )


def _api_url() -> str:
    if not storage_configured():
        raise StorageServiceError("Supabase Storage is not configured.")
    return f"{current_app.config['SUPABASE_URL'].rstrip('/')}/storage/v1"


def _headers(content_type: str | None = None) -> dict[str, str]:
    key = current_app.config["SUPABASE_SERVICE_ROLE_KEY"]
    headers = {"apikey": key, "Authorization": f"Bearer {key}"}
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def _request(
    method: str,
    url: str,
    *,
    data: bytes | None = None,
    content_type: str | None = None,
    allow_not_found: bool = False,
) -> tuple[dict, bytes] | None:
    headers = _headers(content_type)
    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(
            request, timeout=current_app.config.get("SUPABASE_STORAGE_TIMEOUT", 20)
        ) as response:
            return dict(response.headers.items()), response.read()
    except HTTPError as exc:
        if allow_not_found and exc.code == 404:
            return None
        raise StorageServiceError("Supabase Storage rejected the request.", exc.code) from exc
    except (TimeoutError, URLError, OSError) as exc:
        raise StorageServiceError("Supabase Storage could not be reached.") from exc


def _object_url(bucket: str, path: str, operation: str = "object") -> str:
    safe_bucket = quote(bucket, safe="")
    safe_path = quote(path, safe="/")
    return f"{_api_url()}/{operation}/{safe_bucket}/{safe_path}"


def upload_object(
    bucket: str,
    path: str,
    data: bytes,
    content_type: str,
    *,
    upsert: bool = True,
) -> None:
    url = _object_url(bucket, path)
    key = current_app.config["SUPABASE_SERVICE_ROLE_KEY"]
    request = Request(
        url,
        data=data,
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": content_type,
            "x-upsert": "true" if upsert else "false",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=current_app.config.get("SUPABASE_STORAGE_TIMEOUT", 20)):
            return
    except HTTPError as exc:
        raise StorageServiceError("Supabase Storage could not save the file.", exc.code) from exc
    except (TimeoutError, URLError, OSError) as exc:
        raise StorageServiceError("Supabase Storage could not be reached.") from exc


def delete_object(bucket: str, path: str) -> None:
    payload = json.dumps({"prefixes": [path]}).encode("utf-8")
    _request(
        "DELETE",
        f"{_api_url()}/object/{quote(bucket, safe='')}",
        data=payload,
        content_type="application/json",
    )


def download_object(bucket: str, path: str, *, allow_not_found: bool = False) -> bytes | None:
    result = _request(
        "GET",
        _object_url(bucket, path),
        allow_not_found=allow_not_found,
    )
    return result[1] if result is not None else None


def object_info(bucket: str, path: str) -> dict | None:
    result = _request(
        "GET",
        _object_url(bucket, path, "object/info"),
        allow_not_found=True,
    )
    if result is None:
        return None
    try:
        data = json.loads(result[1].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StorageServiceError("Supabase Storage returned invalid file details.") from exc
    if not isinstance(data, dict):
        raise StorageServiceError("Supabase Storage returned invalid file details.")
    return data


def _signed_url(data: dict) -> str:
    signed_url = data.get("signedURL") or data.get("url")
    token = data.get("token")
    if not signed_url:
        raise StorageServiceError("Supabase Storage did not return a signed URL.")
    if signed_url.startswith("http://") or signed_url.startswith("https://"):
        result = signed_url
    else:
        result = urljoin(f"{_api_url()}/", signed_url.lstrip("/"))
    parsed = urlsplit(result)
    expected = urlsplit(current_app.config["SUPABASE_URL"])
    if parsed.scheme != expected.scheme or parsed.netloc != expected.netloc:
        raise StorageServiceError("Supabase Storage returned an unexpected URL host.")
    if token and "token=" not in parsed.query:
        query = urlencode({"token": token})
        parsed = parsed._replace(query=f"{parsed.query}&{query}" if parsed.query else query)
        result = urlunsplit(parsed)
    if not result:
        raise StorageServiceError("Supabase Storage returned an invalid signed URL.")
    return result


def create_signed_upload_url(bucket: str, path: str, *, upsert: bool = False) -> str:
    key = current_app.config["SUPABASE_SERVICE_ROLE_KEY"]
    url = _object_url(bucket, path, "object/upload/sign")
    request = Request(
        url,
        data=json.dumps({"upsert": upsert}).encode("utf-8"),
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "x-upsert": "true" if upsert else "false",
        },
        method="POST",
    )
    try:
        with urlopen(
            request, timeout=current_app.config.get("SUPABASE_STORAGE_TIMEOUT", 20)
        ) as response:
            data = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise StorageServiceError(
            "Supabase Storage could not prepare the upload.", exc.code
        ) from exc
    except (TimeoutError, URLError, OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StorageServiceError("Supabase Storage could not prepare the upload.") from exc
    return _signed_url(data)


def create_signed_read_url(bucket: str, path: str, expires_in: int = 300) -> str:
    payload = json.dumps({"expiresIn": expires_in}).encode("utf-8")
    result = _request(
        "POST",
        _object_url(bucket, path, "object/sign"),
        data=payload,
        content_type="application/json",
    )
    if result is None:
        raise StorageServiceError("Supabase Storage did not return a signed URL.")
    try:
        data = json.loads(result[1].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise StorageServiceError("Supabase Storage returned invalid signed-link data.") from exc
    return _signed_url(data)
