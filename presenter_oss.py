"""Private Alibaba Cloud OSS handoff for explicitly confirmed, prepared presenter media."""
from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import re
import secrets
import stat
import time
from urllib.parse import parse_qs, urlsplit

PREFIX = 'jianwei/presenter/'
PREPARED = {'face.jpg': 'image/jpeg', 'face.mp4': 'video/mp4', 'drive.wav': 'audio/wav'}
MAX_BYTES = 100 * 1024**2


def enabled() -> bool:
    mode = os.getenv('PRESENTER_STORAGE', '').strip().lower()
    if mode in ('', 'trial'):
        return False
    if mode == 'private_oss':
        return True
    raise ValueError('口播存储配置无效，请将 PRESENTER_STORAGE 设为 private_oss 或 trial')


def _sdk():
    try:
        import alibabacloud_oss_v2 as oss
    except ImportError:
        raise RuntimeError('请先安装阿里云 OSS SDK 及其依赖，当前不会使用试用存储') from None
    return oss


def _value(name: str, required=True) -> str:
    key = 'PRESENTER_OSS_' + name
    value = os.getenv(key, '').strip()
    if required and not value:
        raise ValueError(f'私有存储缺少 {key}')
    if value and (not value.isascii() or not value.isprintable() or ' ' in value):
        raise ValueError(f'私有存储的 {key} 格式无效')
    return value


def _settings():
    if not enabled():
        raise ValueError('未启用口播私有 OSS 存储')
    region = _value('REGION')
    if not re.fullmatch(r'[a-z]{2}-[a-z][a-z0-9]*(?:-[a-z0-9]+)*', region) or len(region) > 40:
        raise ValueError('OSS 地域应填写地域编号，如 cn-beijing')
    bucket = _value('BUCKET')
    if not re.fullmatch('[a-z0-9][a-z0-9-]{1,61}[a-z0-9]', bucket):
        raise ValueError('OSS Bucket 需为 3 至 63 位小写字母、数字和中划线，首尾不能为中划线')
    ttl = _value('TTL', False) or '900'
    if not re.fullmatch(r'[0-9]{1,4}', ttl) or not 60 <= int(ttl) <= 3600:
        raise ValueError('PRESENTER_OSS_TTL 应为 60 至 3600 秒的整数')
    access_id = _value('ACCESS_KEY_ID')
    access_secret = _value('ACCESS_KEY_SECRET')
    token = _value('SECURITY_TOKEN', False) or None
    return bucket, region, int(ttl), access_id, access_secret, token


def validate() -> None:
    """No remote validation, credentials discovery, bucket creation or object writes."""
    _settings()
    _sdk()


def _expiry(ttl, expires):
    instant = time.time()
    if expires is not None and (type(expires) is not int or expires <= instant + 2):
        raise ValueError('口播素材授权已到期或即将到期，未签发访问链接')
    return min(instant + ttl, expires) if expires is not None else instant + ttl


def _signed_get(client, sdk, bucket, host, key, ttl, expires):
    deadline = _expiry(ttl, expires)
    result = client.presign(sdk.GetObjectRequest(bucket=bucket, key=key),
                            expiration=datetime.fromtimestamp(deadline, tz=timezone.utc))
    parsed = urlsplit(result.url)
    query = parse_qs(parsed.query)
    lifetimes = query.get('x-oss-expires', [])
    if (result.method != 'GET' or parsed.scheme != 'https' or parsed.netloc != f'{bucket}.{host}'
            or parsed.path != '/' + key or parsed.fragment or not query.get('x-oss-signature')
            or query.get('x-oss-signature-version') != ['OSS4-HMAC-SHA256']
            or len(lifetimes) != 1 or not 0 < int(lifetimes[0]) <= ttl):
        raise RuntimeError('签名地址格式异常')
    starts = datetime.strptime(query['x-oss-date'][0], '%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)
    if not time.time() < starts.timestamp() + int(lifetimes[0]) <= deadline:
        raise RuntimeError('签名地址有效期异常')
    return result.url


def upload(path: Path, *, expires: int | None = None) -> str:
    """Upload only a normalized face or driver selected by the enclosing job.

    The caller checks the job's explicit consent and the selected asset grants immediately
    before every upload. The optional Unix deadline bounds both validation and GET signing.
    A private bucket with a lifecycle rule is required for asynchronous model fetches.
    """
    bucket, region, ttl, access_id, secret, token = _settings()
    _expiry(ttl, expires)
    path = Path(path)
    if path.name not in PREPARED or not path.is_file() or path.is_symlink():
        raise ValueError('仅支持本次确认的标准形象图片、形象视频或驱动录音')
    sdk = _sdk()
    host = f'oss-{region}.aliyuncs.com'
    key = PREFIX + secrets.token_hex(24) + path.suffix
    try:
        provider = sdk.credentials.StaticCredentialsProvider(access_id, secret, token)
        transport = sdk.transport.RequestsHttpClient(connect_timeout=10, readwrite_timeout=120,
                                                      enabled_redirect=False, insecure_skip_verify=False)
        with transport, path.open('rb') as body:
            transport.session.trust_env = False
            client = sdk.Client(sdk.Config(
                region=region, endpoint='https://'+host, signature_version='v4', credentials_provider=provider,
                http_client=transport, retry_max_attempts=1, disable_ssl=False,
                enabled_redirect=False, insecure_skip_verify=False))
            info = os.fstat(body.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= MAX_BYTES:
                raise RuntimeError('素材字节数超出限制')
            acl = client.get_bucket_acl(sdk.GetBucketAclRequest(bucket=bucket))
            if acl.acl != 'private':
                raise RuntimeError('存储空间访问权限异常')
            _expiry(ttl, expires)
            result = client.put_object(sdk.PutObjectRequest(
                bucket=bucket, key=key, body=body, acl='private', content_length=info.st_size,
                content_type=PREPARED[path.name], cache_control='private, no-store',
                server_side_encryption='AES256', forbid_overwrite=True))
            if result.status_code != 200:
                raise RuntimeError('上传结果异常')
            return _signed_get(client, sdk, bucket, host, key, ttl, expires)
    except Exception:
        # Provider exception text can contain the full signed URL, headers or credential scope.
        raise RuntimeError('私有 OSS 上传或签名失败，请检查私有读写权限、授权有效期、地域与网络。未切换试用存储。') from None
