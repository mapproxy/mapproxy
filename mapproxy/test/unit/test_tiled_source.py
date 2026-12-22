# This file is part of the MapProxy project.
# Copyright (C) 2012 Omniscale <http://omniscale.de>
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.


from urllib.error import URLError

import pytest
from PIL import Image

from mapproxy.client.http import HTTPClient, HTTPClientError
from mapproxy.source import SourceError
from mapproxy.client.tile import TileClient, TileURLTemplate
from mapproxy.grid.tile_grid import TileGrid
from mapproxy.srs import SRS
from mapproxy.source.tile import TiledSource
from mapproxy.source.error import HTTPSourceErrorHandler
from mapproxy.query import MapQuery
from mapproxy.test.http import mock_httpd


TEST_SERVER_ADDRESS = ("127.0.0.1", 56413)
TESTSERVER_URL = ("http://%s:%d" % TEST_SERVER_ADDRESS) + "/%(tms_path)s.png"


class TestTileClientOnError(object):

    def setup_method(self):
        self.grid = TileGrid(SRS(4326), bbox=[-180, -90, 180, 90])
        self.client = TileClient(TileURLTemplate(TESTSERVER_URL))

    def test_cacheable_response(self):
        error_handler = HTTPSourceErrorHandler()
        error_handler.add_handler(500, (255, 0, 0), cacheable=True)
        self.source = TiledSource(self.grid, self.client, error_handler=error_handler)

        with mock_httpd(
            TEST_SERVER_ADDRESS,
            [
                (
                    {"path": "/1/0/0.png"},
                    {
                        "body": b"error",
                        "status": 500,
                        "headers": {"content-type": "text/plain"},
                    },
                )
            ],
        ):
            resp = self.source.get_map(
                MapQuery([-180, -90, 0, 90], (256, 256), SRS(4326), format="png")
            )
            assert resp.cacheable
            assert resp.as_image().getcolors() == [((256 * 256), (255, 0, 0))]

    def test_image_response(self):
        error_handler = HTTPSourceErrorHandler()
        error_handler.add_handler(500, (255, 0, 0), cacheable=False)
        self.source = TiledSource(self.grid, self.client, error_handler=error_handler)

        with mock_httpd(
            TEST_SERVER_ADDRESS,
            [
                (
                    {"path": "/1/0/0.png"},
                    {
                        "body": b"error",
                        "status": 500,
                        "headers": {"content-type": "text/plain"},
                    },
                )
            ],
        ):
            resp = self.source.get_map(
                MapQuery([-180, -90, 0, 90], (256, 256), SRS(4326), format="png")
            )
            assert not resp.cacheable
            assert resp.as_image().getcolors() == [((256 * 256), (255, 0, 0))]

    def test_multiple_image_responses(self):
        error_handler = HTTPSourceErrorHandler()
        error_handler.add_handler(500, (255, 0, 0), cacheable=False)
        error_handler.add_handler(204, (255, 0, 127, 200), cacheable=True)
        self.source = TiledSource(self.grid, self.client, error_handler=error_handler)

        with mock_httpd(
            TEST_SERVER_ADDRESS,
            [
                (
                    {"path": "/1/0/0.png"},
                    {
                        "body": b"error",
                        "status": 500,
                        "headers": {"content-type": "text/plain"},
                    },
                ),
                (
                    {"path": "/1/0/0.png"},
                    {
                        "body": b"error",
                        "status": 204,
                        "headers": {"content-type": "text/plain"},
                    },
                ),
            ],
        ):

            resp = self.source.get_map(
                MapQuery([-180, -90, 0, 90], (256, 256), SRS(4326), format="png")
            )
            assert not resp.cacheable
            assert resp.as_image().getcolors() == [((256 * 256), (255, 0, 0))]

            resp = self.source.get_map(
                MapQuery([-180, -90, 0, 90], (256, 256), SRS(4326), format="png")
            )
            assert resp.cacheable
            assert resp.as_image().getcolors() == [((256 * 256), (255, 0, 127, 200))]


class RaisingClient(object):
    # raises HTTPClientError while handling a URLError, like HTTPClient.open does

    def __init__(self, reason, url_template=None, response_code=None):
        self.reason = reason
        self.response_code = response_code
        if url_template is not None:
            self.url_template = TileURLTemplate(url_template)

    def get_tile(self, tile_coord, format=None):
        try:
            raise URLError(self.reason)
        except URLError:
            raise HTTPClientError("No response from URL", response_code=self.response_code)


BLANK_404 = (404, (0, 0, 0, 0), False, False)


class TestFileTileClientOnError(object):
    def setup_method(self):
        self.grid = TileGrid(SRS(4326), bbox=[-180, -90, 180, 90])
        self.query = MapQuery([-180, -90, 0, 90], (256, 256), SRS(4326), format="png")

    def source(self, client, handlers=None):
        error_handler = None
        if handlers is not None:
            error_handler = HTTPSourceErrorHandler()
            for key, color, cacheable, stale in handlers:
                error_handler.add_handler(key, color, cacheable=cacheable, authorize_stale=stale)
        return TiledSource(self.grid, client, error_handler=error_handler)

    def file_source(self, tmp_path, handlers=None, **client_args):
        # as_uri() gives a valid file:/// URI on every OS (drive letter, percent-encoded
        # spaces); '%' must be doubled because TileURLTemplate is %-formatted
        base = tmp_path.as_uri().replace("%", "%%")
        template = TileURLTemplate(base + "/%(tms_path)s.png")
        return self.source(TileClient(template, HTTPClient(**client_args)), handlers)

    def test_missing_file_uses_404_handler(self, tmp_path):
        resp = self.file_source(tmp_path, [BLANK_404]).get_map(self.query)
        assert not resp.cacheable
        assert resp.as_image().getcolors() == [(256 * 256, (0, 0, 0, 0))]

    def test_missing_file_404_keeps_cache_and_stale_flags(self, tmp_path):
        resp = self.file_source(tmp_path, [(404, (255, 0, 127, 200), True, True)]).get_map(self.query)
        assert resp.cacheable and resp.authorize_stale
        assert resp.as_image().getcolors() == [(256 * 256, (255, 0, 127, 200))]

    def test_missing_file_404_handler_with_hidden_details(self, tmp_path):
        source = self.file_source(tmp_path, [BLANK_404], hide_error_details=True)
        resp = source.get_map(self.query)
        assert resp.as_image().getcolors() == [(256 * 256, (0, 0, 0, 0))]

    @pytest.mark.parametrize("hide", [False, True])
    def test_missing_file_without_handler_raises(self, tmp_path, hide):
        with pytest.raises(SourceError) as exc:
            self.file_source(tmp_path, None, hide_error_details=hide).get_map(self.query)
        message = str(exc.value)
        # the OS/locale-specific reason text is deliberately not asserted
        assert "No response from URL" in message
        assert ("(see logs for URL and reason)" in message) is hide
        assert hide is False or str(tmp_path) not in message

    def test_missing_file_other_handler_unchanged(self, tmp_path):
        resp = self.file_source(tmp_path, [("other", (1, 2, 3), True, False)]).get_map(self.query)
        assert resp.cacheable
        assert resp.as_image().getcolors() == [(256 * 256, (1, 2, 3))]

    def test_missing_file_404_and_other_handlers_keep_other(self, tmp_path):
        handlers = [BLANK_404, ("other", (1, 2, 3), True, True)]
        resp = self.file_source(tmp_path, handlers).get_map(self.query)
        assert resp.cacheable and resp.authorize_stale
        assert resp.as_image().getcolors() == [(256 * 256, (1, 2, 3))]

    def test_existing_file_returns_image(self, tmp_path):
        (tmp_path / "1" / "0").mkdir(parents=True)
        Image.new("RGB", (256, 256), (10, 20, 30)).save(str(tmp_path / "1" / "0" / "0.png"))
        resp = self.file_source(tmp_path, [BLANK_404]).get_map(self.query)
        assert resp.as_image().getcolors() == [(256 * 256, (10, 20, 30))]

    def test_unknown_scheme_not_handled(self):
        client = TileClient(TileURLTemplate("htp://example.org/%(tms_path)s.png"), HTTPClient())
        with pytest.raises(SourceError) as exc:
            self.source(client, [BLANK_404]).get_map(self.query)
        assert "unknown url type" in str(exc.value)

    @pytest.mark.parametrize("template, reason, code", [
        ("file:///t/%(tms_path)s.png", PermissionError(13, "Permission denied"), None),
        ("http://tiles.invalid/%(tms_path)s.png", ConnectionRefusedError(111, "Connection refused"), None),
        ("http://tiles.invalid/%(tms_path)s.png", FileNotFoundError(2, "No such file"), None),
        (None, FileNotFoundError(2, "No such file"), None),
        ("file:///t/%(tms_path)s.png", FileNotFoundError(2, "No such file"), 500),
    ])
    def test_other_failures_not_handled_as_404(self, template, reason, code):
        client = RaisingClient(reason, template, response_code=code)
        with pytest.raises(SourceError):
            self.source(client, [BLANK_404]).get_map(self.query)
