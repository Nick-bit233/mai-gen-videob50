"""Run offline with the release interpreter and FFmpeg on PATH."""
import asyncio
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import httpx

from utils import bili_media
from utils.diagnostics import current_report, diagnostic_scope, execute, package_report
from utils.process_errors import ProcessFailure, process_failure, user_error
from utils.video_download import download_one_video


class MediaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / 'asset.m4s'
        scope = diagnostic_scope('下载测试', root=self.root / 'reports')
        scope.__enter__()
        self.addCleanup(scope.__exit__, None, None, None)
        self.report = current_report()
        self.calls = []

    def fetch(self, handler, **options):
        original = httpx.AsyncClient

        def client(**kwargs):
            return original(transport=httpx.MockTransport(handler), **kwargs)

        with patch.object(httpx, 'AsyncClient', client), patch.object(bili_media, 'CHUNK_SIZE', 8):
            asyncio.run(bili_media.download_url_from_bili(
                'https://example.invalid/video?signature=PRIVATE', str(self.out), '视频流', **options))

    def test_closed_range_and_redirect(self):
        data = b'0000ftyp' + bytes(range(30))

        def handler(req):
            if req.url.path == '/video':
                return httpx.Response(302, headers={'location': '/media'})
            a, b = map(int, req.headers['range'][6:].split('-'))
            self.calls.append((a, b))
            return httpx.Response(206, headers={'content-range': f'bytes {a}-{b}/{len(data)}'},
                                  content=data[a:b+1])

        self.fetch(handler)
        self.assertEqual(self.out.read_bytes(), data)
        self.assertEqual(self.calls[0], (0, 0))
        self.assertEqual(self.calls[-1][1], len(data)-1)
        event = self.report.manifest['events'][-1]['value']
        self.assertEqual(event['redirects'], len(self.calls))
        self.assertNotIn('PRIVATE', str(event))

    def test_json_labelled_media_across_ranges(self):
        data = b'\x00\x00\x00\x18ftypisom' + bytes(range(20))

        def handler(req):
            a, b = map(int, req.headers['range'][6:].split('-'))
            self.calls.append((a, b))
            return httpx.Response(206, headers={
                'content-type': 'Application/JSON; charset=utf-8',
                'content-range': f'bytes {a}-{b}/{len(data)}',
            }, content=data[a:b+1])

        with patch.object(bili_media, 'probe_tracks') as probe:
            self.fetch(handler, required={'audio'}, expected=120.106)
        self.assertEqual(self.calls[:2], [(0, 0), (1, 8)])
        self.assertEqual(self.out.read_bytes(), data)
        probe.assert_called_once_with(str(self.out), {'audio'}, 120.106)
        event = self.report.manifest['events'][-1]['value']
        self.assertEqual(event['range_content_type'], 'application/json')

    def test_real_json_range_rejected_early_and_backup_used(self):
        data = b'{"error":"PRIVATE"}' + b' ' * 100

        def handler(req):
            self.calls.append(req.url.host)
            if req.url.host == 'backup.invalid':
                return httpx.Response(200, content=b'0000ftypcomplete')
            a, b = map(int, req.headers['range'][6:].split('-'))
            return httpx.Response(206, headers={
                'content-type': 'application/json',
                'content-range': f'bytes {a}-{b}/{len(data)}',
            }, content=data[a:b+1])

        self.fetch(handler, backups=['https://backup.invalid/a'])
        self.assertLessEqual(len(self.calls), 3)
        self.assertEqual(self.calls[-1], 'backup.invalid')
        self.assertEqual(self.out.read_bytes(), b'0000ftypcomplete')
        self.assertNotIn('PRIVATE', str(self.report.manifest['events']))

    def test_full_response_replaces_previously_validated_header(self):
        data = b'0000ftypcomplete'

        def handler(req):
            a, b = map(int, req.headers['range'][6:].split('-'))
            if a >= 8:
                return httpx.Response(200, content=b'!' * len(data))
            return httpx.Response(206, headers={'content-range': f'bytes {a}-{b}/{len(data)}'},
                                  content=data[a:b+1])

        with self.assertRaisesRegex(bili_media.MediaError, '媒体头无效'):
            self.fetch(handler)

    def test_range_unsupported_once(self):
        def handler(req):
            self.calls.append(req.headers.get('range'))
            if self.calls[-1]:
                return httpx.Response(416)
            return httpx.Response(200, content=b'0000ftypcomplete')

        self.fetch(handler)
        self.assertEqual(self.calls, ['bytes=0-0', None])
        self.assertEqual(self.out.read_bytes(), b'0000ftypcomplete')

    def test_refusal_switches_to_another_node_and_retries_one_transient_error(self):
        def handler(req):
            self.calls.append(req.url.host)
            if req.url.host == 'example.invalid':
                return httpx.Response(403)
            if len(self.calls) == 2:
                return httpx.Response(503)
            return httpx.Response(200, content=b'0000ftypcomplete')

        with patch.object(asyncio, 'sleep') as backoff:
            self.fetch(handler, backups=['https://backup.invalid/a'])
        self.assertEqual(self.calls, ['example.invalid', 'backup.invalid', 'backup.invalid'])
        backoff.assert_awaited_once()

    def fetch_with_ticks(self, handler, backups):
        # Advance the reader one chunk per simulated second, without wall-clock sleeps.
        async def tick(tasks, timeout):
            self.assertEqual(timeout, 1)
            await asyncio.sleep(0)
            done = {task for task in tasks if task.done()}
            return done, tasks - done

        with patch.object(asyncio, 'wait', tick):
            self.fetch(handler, backups=backups)

    def fetch_at_rates(self, rates, backups=('https://backup.invalid/a',), backup_status=200,
                       return_status=None):
        class Stream(httpx.AsyncByteStream):
            async def __aiter__(self):
                for size in rates:
                    yield b'0000ftyp' + bytes(size - 8)
                    await asyncio.sleep(0)

        def handler(req):
            self.calls.append(req.url.host)
            if req.url.host == 'example.invalid':
                if return_status and len(self.calls) > 1:
                    return httpx.Response(return_status)
                return httpx.Response(200, stream=Stream())
            return httpx.Response(backup_status, content=b'0000ftypbackup')

        self.fetch_with_ticks(handler, backups)

    def test_ten_slow_seconds_switch_without_retry_and_replace_partial_file(self):
        self.fetch_at_rates([20_000] * 12)
        self.assertEqual(self.calls, ['example.invalid', 'backup.invalid'])
        self.assertEqual(self.out.read_bytes(), b'0000ftypbackup')
        primary = self.report.manifest['events'][-2]['value']
        self.assertEqual(primary['received_bytes'], 200_000)
        self.assertIn('100 KB/s', primary['reason'])

    def test_reaching_threshold_resets_consecutive_slow_seconds(self):
        rates = [20_000] * 9 + [100_000] + [20_000] * 9
        self.fetch_at_rates(rates)
        self.assertEqual(self.calls, ['example.invalid'])
        self.assertEqual(self.out.stat().st_size, sum(rates))

    def test_slow_only_source_finishes(self):
        self.fetch_at_rates([20_000] * 12, backups=())
        self.assertEqual(self.calls, ['example.invalid'])
        self.assertEqual(self.out.stat().st_size, 240_000)

    def test_slow_source_finishes_after_backup_refusal(self):
        for status in (403, 404):
            with self.subTest(status=status):
                self.calls.clear()
                self.fetch_at_rates([20_000] * 12, backup_status=status)
                self.assertEqual(self.calls, ['example.invalid', 'backup.invalid', 'example.invalid'])
                self.assertEqual(self.out.read_bytes(), (b'0000ftyp' + bytes(19_992)) * 12)

    def test_slow_fallback_only_once_after_all_mirrors_fail(self):
        with self.assertRaisesRegex(bili_media.MediaError, '503'):
            self.fetch_at_rates([20_000] * 12, backups=['https://b.invalid', 'https://c.invalid'],
                                backup_status=403, return_status=503)
        self.assertEqual(self.calls, ['example.invalid', 'b.invalid', 'c.invalid', 'example.invalid'])

    def test_backup_rate_limit_stops_before_slow_fallback(self):
        with self.assertRaisesRegex(bili_media.MediaError, '429'):
            self.fetch_at_rates([20_000] * 12, backups=['https://backup.invalid', 'https://c.invalid'],
                                backup_status=429)
        self.assertEqual(self.calls, ['example.invalid', 'backup.invalid'])

    def test_slow_backup_can_be_the_fallback(self):
        class SlowStream(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'0000ftyp'
                for _ in range(12):
                    await asyncio.sleep(0)
                    yield b'x'

        def handler(req):
            self.calls.append(req.url.host)
            if req.url.host == 'b.invalid':
                return httpx.Response(200, stream=SlowStream())
            return httpx.Response(403)

        self.fetch_with_ticks(handler, ['https://b.invalid', 'https://c.invalid'])
        self.assertEqual(self.calls, ['example.invalid', 'b.invalid', 'c.invalid', 'b.invalid'])
        self.assertEqual(self.out.read_bytes(), b'0000ftyp' + b'x' * 12)
        event = self.report.manifest['events'][-1]['value']
        self.assertTrue(event['slow_fallback'])
        self.assertEqual(event['mirror'], 1)

    def test_probe_byte_alone_does_not_qualify_for_fallback(self):
        async def handler(req):
            self.calls.append((req.url.host, req.headers['range']))
            if req.url.host == 'backup.invalid':
                return httpx.Response(404)
            if req.headers['range'] == 'bytes=0-0':
                return httpx.Response(206, headers={'content-range': 'bytes 0-0/100'}, content=b'0')
            for _ in range(12):
                await asyncio.sleep(0)
            self.fail('The stalled request should have been cancelled')

        with self.assertRaisesRegex(bili_media.MediaError, '404'):
            self.fetch_with_ticks(handler, ['https://backup.invalid'])
        self.assertEqual(self.calls, [('example.invalid', 'bytes=0-0'),
                                      ('example.invalid', 'bytes=1-8'),
                                      ('backup.invalid', 'bytes=0-0')])

    def test_invalid_body_and_wrong_ranges(self):
        for status, headers, body in (
            (200, {}, b''),
            (200, {}, b'<html>denied</html>'),
            (200, {'content-type': 'text/html'}, b'0000ftypfake'),
            (200, {'content-type': 'application/json'}, b'0000ftypfake'),
            (206, {'content-type': 'application/json', 'content-range': 'bytes 1-1/100'}, b'0'),
            (206, {'content-type': 'application/json', 'content-range': 'bytes 0-0/1'}, b'\x00'),
            (206, {}, b'0'),
            (206, {'content-range': 'bytes 1-1/100'}, b'0'),
            (206, {'content-range': 'bytes 0-0/100'}, b'12'),
        ):
            with self.subTest(status=status, headers=headers, body=body):
                with self.assertRaises(bili_media.MediaError):
                    self.fetch(lambda _: httpx.Response(status, headers=headers, content=body))

    def test_rate_limit_never_retried(self):
        def handler(req):
            self.calls.append(req)
            return httpx.Response(429)

        with self.assertRaisesRegex(bili_media.MediaError, '429'):
            self.fetch(handler, backups=['https://backup.invalid/v'])
        self.assertEqual(len(self.calls), 1)

    def test_partial_track_not_hidden_by_container_duration(self):
        content = {'format': {'duration': '6'}, 'streams': [
            {'codec_type': 'video', 'codec_name': 'h264', 'duration': '2'},
            {'codec_type': 'audio', 'codec_name': 'aac', 'duration': '6'}]}
        with patch('utils.AccelRenderer.get_ffmpeg_binary', return_value='ffprobe'), \
                patch.object(bili_media, 'execute', return_value=subprocess.CompletedProcess(
                    [], 0, json.dumps(content))):
            with self.assertRaisesRegex(bili_media.MediaError, '视频轨时长'):
                bili_media.probe_tracks('part', {'video'}, 6)
            with self.assertRaisesRegex(bili_media.MediaError, '相差'):
                bili_media.probe_tracks('out', {'video', 'audio'})

    def test_diagnostics_keep_command_and_cause_out_of_ui(self):
        cmd = [sys.executable, '-c', 'import sys;sys.stderr.write("No space left on device");sys.exit(7)']
        with self.assertRaisesRegex(ProcessFailure, '空间不足') as caught:
            execute(cmd, '音频封装')
        self.assertNotIn('sys.stderr', user_error(caught.exception))
        attempt = self.report.manifest['attempts'][0]
        self.assertEqual(attempt['returncode'], 7)
        self.assertIn('空间不足', attempt['reason'])
        self.assertNotIn('sys.stderr', attempt['reason'])
        self.assertEqual(attempt['command'], cmd)
        self.assertIn('No space left', (self.report.directory / attempt['stderr']).read_text())

    def test_windows_status_and_wrapped_error(self):
        for code, marker in [(3199971767, '媒体'), (-1094995529, '媒体'),
                             (0xc0000005, '访问冲突'), (0xc000013a, '中断'), (41, '退出码 41')]:
            self.assertIn(marker, str(process_failure('测试', code)))
        exc = subprocess.CalledProcessError(1, ['ffmpeg', '-i', 'PRIVATE'], stderr=b'Invalid data found')
        wrapped = RuntimeError('outer')
        wrapped.__cause__ = exc
        self.assertIn('输入媒体', user_error(wrapped))
        self.assertNotIn('PRIVATE', user_error(wrapped))
        self.assertIn('超时', user_error(subprocess.TimeoutExpired(['ffmpeg', 'PRIVATE'], 3)))
        self.assertNotIn('PRIVATE', user_error(RuntimeError(str(exc))))

    def test_second_input_is_identified_without_echoing_the_command(self):
        error = process_failure("音视频合并", 3199971767,
                                "[in#1 @ 0x123] Error opening input: Invalid data found when processing input")
        self.assertIn("第 2 个输入文件无法解析", user_error(error))
        self.assertNotIn("0x123", user_error(error))

    def test_bad_cache_failure_keeps_original_and_reports_source(self):
        target = self.root / 'maimai-4-3-1.mp4'
        target.write_bytes(b'prior')

        class Downloader:
            @staticmethod
            def valid_cache(_):
                return False

            @staticmethod
            def download_video(video_id, name, output, **kwargs):
                Path(output, name + '.mp4').write_bytes(b'partial')
                raise subprocess.CalledProcessError(3199971767, [
                    'ffmpeg', '-i', 'https://media.invalid/file?upsig=PRIVATE'])

        song = dict(chart_id=4, chart_type=1, level_index=3, song_name='测试曲',
                    game_type='maimai', video_info_match={'id': 'BV1BJn1zfE26', 'p_index': 2})
        info = download_one_video(Downloader(), None, song, str(self.root))
        self.assertEqual(info['status'], 'error')
        self.assertIn('媒体', info['info'])
        self.assertNotIn('Command', info['info'])
        self.assertNotIn('PRIVATE', info['info'])
        self.assertEqual(target.read_bytes(), b'prior')
        self.assertFalse(list(self.root.glob('download-*')))
        with zipfile.ZipFile(io.BytesIO(package_report(self.report.directory))) as z:
            self.assertNotIn(b'PRIVATE', b''.join(z.read(name) for name in z.namelist()))
            events = json.loads(z.read('report.json'))['events']
        detail = next(e['value'] for e in events if e['name'] == 'download_failed')
        self.assertEqual(detail['page_index'], 2)
        self.assertEqual(detail['source'], 'BV1BJn1zfE26')


if __name__ == '__main__':
    unittest.main()
