import os
from types import SimpleNamespace

import pytest

from mapproxy.cache.file import FileCache
from mapproxy.seed.cleanup import simple_cleanup


@pytest.mark.parametrize('remove_all', [False, True])
def test_simple_cleanup_dry_run_keeps_cache(tmp_path, remove_all):
    cache = FileCache(str(tmp_path), 'png')
    empty_dir = os.path.join(cache.level_location(0), '000')
    os.makedirs(empty_dir)
    tile_dir = os.path.join(cache.level_location(1), '000')
    os.makedirs(tile_dir)
    tile = os.path.join(tile_dir, '000.png')
    with open(tile, 'wb'):
        pass
    os.utime(tile, (0, 0))
    task = SimpleNamespace(levels=[0, 1], tile_manager=SimpleNamespace(cache=cache),
                           remove_timestamp=100, remove_all=remove_all)

    simple_cleanup(task, dry_run=True)

    assert os.path.isdir(empty_dir)
    assert os.path.exists(tile)
