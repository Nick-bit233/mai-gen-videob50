"""Download one Bilibili rendition at a time and verify its media contract."""
import asyncio
import json
import math
import re

import httpx
from bilibili_api import HEADERS

from utils.diagnostics import current_report, execute
from utils.process_errors import ProcessFailure

CHUNK_SIZE = 4 * 1024 * 1024
MIN_BYTES_PER_SECOND = 100_000
SLOW_SECONDS = 10
MP4_BOX_TYPES = (b'ftyp', b'styp', b'moov', b'free', b'sidx', b'mdat', b'moof')


class MediaError(RuntimeError):
    """Public explanation; never store a signed URL or a response body here."""


class _SlowTransfer(MediaError):
    """A slow transfer may still be usable if all other mirrors fail."""


class _HTTPError(MediaError):
    def __init__(self, status):
        self.status = status
        reason = {
            401: '媒体授权失效，请重新登录',
            403: '媒体节点拒绝访问',
            404: '媒体地址不存在或已过期',
            410: '媒体地址已失效',
            412: '服务端拒绝请求，请稍后重试',
            416: '媒体节点不接受请求的字节范围',
            429: '请求过于频繁，请稍后重试',
            567: '媒体节点拒绝了下载请求',
        }.get(status, '媒体服务暂时不可用' if status >= 500 else '媒体请求失败')
        super().__init__(f'HTTP {status}，{reason}')


def probe_tracks(path, required, expected=None):
    from utils.AccelRenderer import get_ffmpeg_binary

    stage = '检查下载文件'
    if len(required) == 1:
        stage = '检查视频流' if 'video' in required else '检查音频流'
    result = execute([get_ffmpeg_binary('ffprobe'), '-v', 'error', '-protocol_whitelist', 'file',
                      '-show_entries', 'stream=codec_type,codec_name,duration:stream_disposition=attached_pic:format=duration',
                      '-of', 'json', path], stage, timeout=30)
    try:
        data = json.loads(result.stdout)
    except ValueError as exc:
        raise MediaError(f'{stage}失败，无法解析媒体轨道信息。') from exc
    durations = []
    for kind, name in (('video', '视频'), ('audio', '音频')):
        if kind not in required:
            continue
        stream = next((s for s in data.get('streams', []) if s.get('codec_type') == kind
                       and s.get('codec_name') and not s.get('disposition', {}).get('attached_pic')), None)
        if not stream:
            raise MediaError(f'文件中缺少有效的{name}轨道。')
        value = stream.get('duration')
        # The container duration alone cannot detect a short track in a merged MP4.
        if not value or value == 'N/A':
            if len(required) > 1:
                raise MediaError(f'无法确定{name}轨时长，请检查视频是否完整。')
            value = data.get('format', {}).get('duration')
        try:
            seconds = float(value)
        except (TypeError, ValueError):
            raise MediaError(f'无法读取{name}轨时长。') from None
        if not math.isfinite(seconds) or seconds <= 0:
            raise MediaError(f'{name}轨时长无效。')
        if expected and abs(seconds - expected) > 2:
            raise MediaError(f'{name}轨时长 {seconds:.2f} 秒，与播放信息 {expected:.2f} 秒不符。')
        durations.append(seconds)
    if durations and max(durations) - min(durations) > 2:
        raise MediaError(f'音视频轨道时长相差 {max(durations) - min(durations):.2f} 秒，文件可能不完整。')


async def _fetch(client, url, path, stats):
    # Some nodes require a closed interval. Discover the size without guessing EOF.
    total = None
    offset = 0
    ranges = True
    head = b''
    with open(path, 'wb') as dest:
        while total is None or offset < total:
            end = 0 if total is None else min(offset + CHUNK_SIZE, total) - 1
            headers = {'Accept-Encoding': 'identity'}
            if ranges:
                headers['Range'] = f'bytes={offset}-{end}'
            async with client.stream('GET', url, headers=headers) as response:
                status = response.status_code
                stats.update(host=response.url.host, status=status, offset=offset,
                             redirects=stats.get('redirects', 0) + len(response.history))
                if status == 416 and ranges and not offset:
                    ranges = False
                    stats['plain_get'] = True
                    continue
                if status not in (200, 206):
                    raise _HTTPError(status)
                mime = response.headers.get('content-type', '').partition(';')[0].strip().lower()
                # Some Bilibili nodes label every range of a DASH track as JSON (#132).
                # Only trust it after checking the range and the assembled media header.
                if status == 206 and mime == 'application/json':
                    stats['range_content_type'] = mime
                elif mime.startswith('text/') or 'json' in mime or 'xml' in mime:
                    raise MediaError(f'HTTP {status} 返回网页或错误文本，并非媒体。')
                raw_length = response.headers.get('content-length')
                if raw_length is not None and not re.fullmatch(r'[0-9]+', raw_length):
                    raise MediaError('响应长度无效。')
                length = int(raw_length) if raw_length is not None else None
                cr = response.headers.get('content-range')
                if status == 206:
                    match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', cr or '', re.I)
                    if not ranges or not match:
                        raise MediaError('分段响应的 Content-Range 无效。')
                    start, last, size = map(int, match.groups())
                    if start != offset or last != end or size <= last or (total is not None and size != total):
                        raise MediaError('媒体分段位置或总长度不一致。')
                    expected = end - offset + 1
                    if length is not None and length != expected:
                        raise MediaError('媒体分段长度不一致。')
                    total = size
                else:
                    if cr or (total is not None and length is not None and length != total):
                        raise MediaError('完整响应长度或范围异常。')
                    # A mirror ignoring Range may send the full file, even mid-transfer.
                    dest.seek(0)
                    dest.truncate()
                    stats.pop('valid_header', None)
                    head = b''
                    expected = total if total is not None else length
                received = 0
                # Count incoming bytes across ranges, without waiting for a 64 KiB buffer.
                async for part in response.aiter_bytes():
                    received += len(part)
                    stats['received_bytes'] = stats.get('received_bytes', 0) + len(part)
                    if expected is not None and received > expected:
                        raise MediaError('媒体数据超出声明长度。')
                    # The initial bytes=0-0 probe only supplies the first byte.
                    if len(head) < 8:
                        head += part[:8 - len(head)]
                        if len(head) == 8:
                            if not (head.startswith(b'FLV') or head[4:8] in MP4_BOX_TYPES):
                                raise MediaError('媒体头无效，响应可能是错误页面。')
                            stats['valid_header'] = True
                    dest.write(part)
                stats['bytes'] = dest.tell()
                if not received or (expected is not None and received != expected):
                    raise MediaError('媒体为空或下载不完整。')
                if status == 200:
                    break
                offset += received

    if len(head) < 8:
        raise MediaError('媒体头不完整。')


async def _fetch_with_speed_check(client, url, path, stats):
    # Check even when a read is stalled. A fast second resets the streak.
    transfer = asyncio.create_task(_fetch(client, url, path, stats))
    previous = slow = 0
    try:
        while True:
            done, _ = await asyncio.wait({transfer}, timeout=1)
            if done:
                return await transfer
            current = stats.get('received_bytes', 0)
            slow = slow + 1 if current - previous < MIN_BYTES_PER_SECOND else 0
            previous = current
            if slow >= SLOW_SECONDS:
                raise _SlowTransfer(f'连续 {SLOW_SECONDS} 秒下载速度低于 {MIN_BYTES_PER_SECOND // 1000} KB/s，切换备用地址。')
    finally:
        if not transfer.done():
            transfer.cancel()
            await asyncio.gather(transfer, return_exceptions=True)


async def download_url_from_bili(url, out, info, *, backups=(), required=None, expected=None):
    if isinstance(backups, str):
        backups = [backups]
    candidates = []
    for item in [url, *(backups or ())]:
        if isinstance(item, str) and item.startswith(('https://', 'http://')) and item not in candidates:
            candidates.append(item)
    if not candidates:
        raise MediaError(f'{info}没有可用的媒体地址。')

    errors = []
    report = current_report()
    async with httpx.AsyncClient(headers=HEADERS, timeout=httpx.Timeout(30, connect=10),
                                 follow_redirects=True, max_redirects=5) as client:
        # One transient retry across mirrors, plus at most one final slow-source fallback.
        retry_left = True
        slow_index = None
        for attempt in range(len(candidates) + 1):
            fallback = attempt == len(candidates)
            if fallback and slow_index is None:
                break
            index = slow_index if fallback else attempt
            candidate = candidates[index]
            while True:
                stats = {'track': info, 'mirror': index}
                if fallback:
                    stats['slow_fallback'] = True
                transient = False
                try:
                    # Both the last mirror and the final fallback use normal timeouts.
                    fetch = _fetch_with_speed_check if attempt + 1 < len(candidates) else _fetch
                    await fetch(client, candidate, out, stats)
                    if required:
                        probe_tracks(out, required, expected)
                except _SlowTransfer as exc:
                    reason = str(exc)
                    # A one-byte probe alone does not qualify for fallback.
                    if slow_index is None and stats.get('valid_header'):
                        slow_index = index
                except _HTTPError as exc:
                    reason = str(exc)
                    transient = exc.status in (500, 502, 503, 504)
                    if exc.status == 429:
                        report.note('media_request', dict(stats, reason=reason))
                        raise MediaError(f'{info}下载失败，{reason}。') from None
                except (MediaError, ProcessFailure) as exc:
                    reason = str(exc)
                except (httpx.HTTPError, httpx.InvalidURL) as exc:
                    stats['exception'] = type(exc).__name__
                    transient = isinstance(exc, (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError))
                    if isinstance(exc, httpx.TimeoutException):
                        reason = '连接或接收媒体数据超时'
                    elif isinstance(exc, httpx.TooManyRedirects):
                        reason = '媒体地址重定向次数过多'
                    else:
                        reason = '与媒体节点通信失败'
                else:
                    report.note('media_request', stats)
                    return
                report.note('media_request', dict(stats, reason=reason))
                if transient and retry_left and not fallback:
                    retry_left = False
                    await asyncio.sleep(1)
                    continue
                label = f'备用{index}' if index else '主地址'
                if fallback:
                    errors = errors[:2]
                    label = f'回退至{label}'
                errors.append(f'{label} {reason}')
                break
    raise MediaError(f'{info}下载失败（{"；".join(errors[:3])}）。请检查视频能否播放，或更换视频来源。')
