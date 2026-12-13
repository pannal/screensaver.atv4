"""
   This file is part of screensaver.atv4 - https://github.com/enen92/screensaver.atv4

   SPDX-License-Identifier: GPL-2.0-only
   See LICENSE for more information.
"""

# Cross-host redirect coverage for the manifest and offline download paths.
# The HTTPS transport is faked at AppleAerialHTTPSHandler.do_open, so the real
# urllib opener, redirect handler and per-hop context selection all run.

import email
import io
import os
import ssl
import tarfile
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.response import addinfourl

from kodi_stubs import install

install()

from resources.lib import commonatv, downloader, playlist  # noqa: E402

APPLE_TAR_URL = "https://sylvan.apple.com/Aerials/resources-15.tar"
APPLE_VIDEO_URL = "https://sylvan.apple.com/Videos/scene.mov"
OTHER_HOST = "https://cdn.example.test"


def make_response(url, code, body=b"", headers=None):
    message = email.message_from_string(
        "".join(f"{key}: {value}\n" for key, value in (headers or {}).items()),
        _class=email.message.Message,
    )
    response = addinfourl(io.BytesIO(body), message, url, code)
    response.msg = "Found" if code == 302 else "OK"
    return response


class FakeTransport:
    """Serve a 302 from Apple to another HTTPS host, then a 200 there."""

    def __init__(self, routes):
        self.routes = routes
        self.hops = []

    def install(self):
        transport = self

        def do_open(handler, http_class, req, **kwargs):
            transport.hops.append((req.full_url, kwargs["context"]))
            return transport.routes[req.full_url]()

        return patch.object(commonatv.AppleAerialHTTPSHandler, "do_open", do_open)


def redirect_to(target):
    return lambda: make_response(target, 302, headers={"Location": target})


class CrossHostRedirectTests(unittest.TestCase):
    def assert_apple_hop_unverified(self, context):
        self.assertEqual(ssl.CERT_NONE, context.verify_mode)
        self.assertFalse(context.check_hostname)

    def assert_hop_verified(self, context):
        self.assertEqual(ssl.CERT_REQUIRED, context.verify_mode)
        self.assertTrue(context.check_hostname)

    def test_manifest_redirect_off_apple_restores_verification(self):
        target = f"{OTHER_HOST}/Aerials/resources-15.tar"
        entries = b'{"assets": []}'
        tar_bytes = io.BytesIO()
        with tarfile.open(fileobj=tar_bytes, mode="w") as archive:
            info = tarfile.TarInfo("entries.json")
            info.size = len(entries)
            archive.addfile(info, io.BytesIO(entries))

        transport = FakeTransport({
            APPLE_TAR_URL: redirect_to(target),
            target: lambda: make_response(target, 200, tar_bytes.getvalue()),
        })

        with tempfile.TemporaryDirectory() as tmp, transport.install(), \
                patch.object(playlist, "apple_local_tar_path", os.path.join(tmp, "resources.tar")), \
                patch.object(playlist, "addon_path", tmp):
            playlist.get_latest_entries_from_apple()
            with open(os.path.join(tmp, "resources", "entries.json"), "rb") as f:
                self.assertEqual(entries, f.read())

        self.assertEqual([APPLE_TAR_URL, target], [url for url, _ in transport.hops])
        self.assert_apple_hop_unverified(transport.hops[0][1])
        self.assert_hop_verified(transport.hops[1][1])

    def test_offline_download_redirect_off_apple_restores_verification(self):
        target = f"{OTHER_HOST}/Videos/scene.mov"
        body = b"video-bytes"
        transport = FakeTransport({
            APPLE_VIDEO_URL: redirect_to(target),
            target: lambda: make_response(
                target, 200, body, {"Content-Length": str(len(body))}
            ),
        })
        subject = downloader.Downloader()
        subject.dp = Mock()

        with tempfile.TemporaryDirectory() as tmp, transport.install():
            path = os.path.join(tmp, "scene.mov")
            subject.download(path, APPLE_VIDEO_URL, "scene.mov")
            with open(path, "rb") as f:
                self.assertEqual(body, f.read())

        self.assertEqual([APPLE_VIDEO_URL, target], [url for url, _ in transport.hops])
        self.assert_apple_hop_unverified(transport.hops[0][1])
        self.assert_hop_verified(transport.hops[1][1])

    def test_redirect_within_apple_host_stays_unverified(self):
        target = "https://sylvan.apple.com/Videos/scene-moved.mov"
        transport = FakeTransport({
            APPLE_VIDEO_URL: redirect_to(target),
            target: lambda: make_response(target, 200, b"ok"),
        })

        with transport.install():
            with commonatv.open_url(APPLE_VIDEO_URL) as response:
                self.assertEqual(b"ok", response.read())

        for _, context in transport.hops:
            self.assert_apple_hop_unverified(context)

    def test_non_apple_https_is_verified_from_the_first_hop(self):
        url = f"{OTHER_HOST}/a.mov"
        transport = FakeTransport({url: lambda: make_response(url, 200, b"ok")})

        with transport.install():
            commonatv.open_url(url).close()

        self.assert_hop_verified(transport.hops[0][1])


if __name__ == "__main__":
    unittest.main()
