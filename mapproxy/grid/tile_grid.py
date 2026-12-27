import math
from typing import NamedTuple, Optional, Any, TypeGuard, Union

from mapproxy.grid import (NoTiles, GridError, _create_tile_list, default_bboxs,
                           grid_bbox, origin_from_string, TileCoord)
from mapproxy.grid.resolutions import (aligned_resolutions, resolutions,
                                       pyramid_res_level, get_resolution,
                                       res_to_ogc_scale)
from mapproxy.srs import WEBMERCATOR_EPSG, get_epsg_num, SRS, ogc_crs_url_to_auth_code, _SRS
from mapproxy.util.bbox import bbox_equals, bbox_intersects, merge_bbox, BBOX
from mapproxy.util.immutable_dict_list import ImmutableDictList

geodetic_epsg_codes = [4326]


class NamedGridList(ImmutableDictList):
    def __init__(self, items):
        tmp = []
        for i, value in enumerate(items):
            if isinstance(value, (tuple, list)):
                name, value = value
            else:
                name = str('%02d' % i)
            tmp.append((name, value))
        super().__init__(tmp)


def tile_grid_for_epsg(epsg, bbox=None, tile_size=(256, 256), res=None):
    """
    Create a tile grid that matches the given epsg code:

    :param epsg: the epsg code
    :type epsg: 'EPSG:0000', '0000' or 0000
    :param bbox: the bbox of the grid
    :param tile_size: the size of each tile
    :param res: a list with all resolutions
    """
    epsg = get_epsg_num(epsg)
    if epsg in geodetic_epsg_codes:
        return TileGrid(epsg, is_geodetic=True, bbox=bbox, tile_size=tile_size, res=res)
    return TileGrid(epsg, bbox=bbox, tile_size=tile_size, res=res)


def tile_grid(srs=None, bbox=None, bbox_srs=None, tile_size=(256, 256),
              res=None, res_factor=2.0, threshold_res=None,
              num_levels=None, min_res=None, max_res=None,
              stretch_factor=1.15, max_shrink_factor=4.0,
              align_with=None, origin='ll', name=None
              ):
    """
    This function creates a new TileGrid.
    """
    if srs is None:
        srs = 'EPSG:900913'
    srs = SRS(srs)

    if not bbox:
        bbox = default_bboxs.get(srs)
        if not bbox:
            raise ValueError('need a bbox for grid with %s' % srs)

    bbox = grid_bbox(bbox, srs=srs, bbox_srs=bbox_srs)

    if res:
        if isinstance(res, list):
            if isinstance(res[0], (tuple, list)):
                # named resolutions
                res = sorted(res, key=lambda x: x[1], reverse=True)
            else:
                res = sorted(res, reverse=True)
            assert min_res is None
            assert max_res is None
            assert align_with is None
        else:
            raise ValueError("res is not a list, use res_factor for float values")

    elif align_with is not None:
        res = aligned_resolutions(align_with.resolutions, min_res, max_res, res_factor, num_levels, bbox, tile_size)
    else:
        res = resolutions(min_res, max_res, res_factor, num_levels, bbox, tile_size)

    _origin = origin_from_string(origin)

    return TileGrid(srs, bbox=bbox, tile_size=tile_size, res=res, threshold_res=threshold_res,
                    stretch_factor=stretch_factor, max_shrink_factor=max_shrink_factor,
                    origin=_origin, name=name)


class UnsupportedException(Exception):
    def __init__(self, arg):
        super().__init__(arg)


def tile_grid_from_ogc_tile_matrix_set(ogc_tile_matrix_set):
    """ Return a TileGrid instance from the JSON representation of a
        OGC Two Dimensional Tile Matrix Set (https://docs.ogc.org/is/17-083r4/17-083r4.html)
    """

    srs = ogc_tile_matrix_set["crs"]
    try:
        srs = SRS(ogc_crs_url_to_auth_code(srs))
    except Exception:
        raise UnsupportedException(f"CRS {srs} is not supported")
    tileMatrices = ogc_tile_matrix_set["tileMatrices"]
    tileWidth = None
    tileHeight = None
    cornerOfOrigin = None
    origin = None
    bbox = None
    res = []
    grid_sizes = []
    for tileMatrix in tileMatrices:
        if "variableMatrixWidths" in tileMatrix:
            raise UnsupportedException("Tile matrix with variableMatrixWidths are not supported")

        cellSize = tileMatrix["cellSize"]
        matrixWidth = tileMatrix["matrixWidth"]
        matrixHeight = tileMatrix["matrixHeight"]

        if tileWidth is None:
            tileWidth = tileMatrix["tileWidth"]
            tileHeight = tileMatrix["tileHeight"]
            pointOfOrigin = tileMatrix["pointOfOrigin"]
            if srs.is_axis_order_ne:
                x = pointOfOrigin[1]
                y = pointOfOrigin[0]
            else:
                x = pointOfOrigin[0]
                y = pointOfOrigin[1]

            cornerOfOrigin = tileMatrix["cornerOfOrigin"]
            if cornerOfOrigin == "topLeft":
                origin = 'ul'
                bbox = [x,
                        y - tileHeight * matrixHeight * cellSize,
                        x + tileWidth * matrixWidth * cellSize,
                        y]
            elif cornerOfOrigin == "bottomLeft":
                origin = 'll'
                bbox = [x, y,
                        x + tileWidth * matrixWidth * cellSize,
                        y + tileHeight * matrixHeight * cellSize]
            else:
                raise UnsupportedException(f"Invalid cornerOfOrigin={cornerOfOrigin}")

        else:
            if tileWidth != tileMatrix["tileWidth"]:
                raise UnsupportedException("Tile matrix set with varying tileWidth depending on tile matrix")
            if tileHeight != tileMatrix["tileHeight"]:
                raise UnsupportedException("Tile matrix set with varying tileHeight depending on tile matrix")
            if pointOfOrigin != tileMatrix["pointOfOrigin"]:
                raise UnsupportedException("Tile matrix set with varying pointOfOrigin depending on tile matrix")
            if cornerOfOrigin != tileMatrix["cornerOfOrigin"]:
                raise UnsupportedException("Tile matrix set with varying cornerOfOrigin depending on tile matrix")

        res.append(cellSize)
        grid_sizes.append((matrixWidth, matrixHeight))

    tilegrid = TileGrid(srs=srs, bbox=bbox, tile_size=(tileWidth, tileHeight),
                    res=res, is_geodetic=srs.is_latlong, origin=origin,
                    name=ogc_tile_matrix_set["id"])

    grids = []
    for idx, name in enumerate(tilegrid.resolutions.keys()):
        grids.append((name, grid_sizes[idx]))
    tilegrid.grid_sizes = NamedGridList(grids)

    return tilegrid


class TileGrid(object):
    """
    This class represents a regular tile grid. The first level (0) contains a single
    tile, the origin is bottom-left.

    :ivar levels: the number of levels
    :ivar tile_size: the size of each tile in pixel
    :type tile_size: ``int(with), int(height)``
    :ivar srs: the srs of the grid
    :type srs: `SRS`
    :ivar bbox: the bbox of the grid, tiles may overlap this bbox
    """

    spheroid_a = 6378137.0  # for 900913
    flipped_y_axis = False
    srs: _SRS

    def __init__(self, srs: Union[_SRS, int, str] = 900913, bbox: Optional[BBOX] = None,
                 tile_size: tuple[int, int] = (256, 256), res: Optional[list[float]] = None,
                 threshold_res: Optional[list[float]] = None, is_geodetic=False, levels: Optional[int] = None,
                 stretch_factor=1.15, max_shrink_factor=4.0, origin: str = 'll',
                 name: Optional[str] = None):
        """
        :param stretch_factor: allow images to be scaled up by this factor
            before the next level will be selected
        :param max_shrink_factor: allow images to be scaled down by this
            factor before NoTiles is raised

        >>> grid = TileGrid(srs=900913)
        >>> [round(x, 2) for x in grid.bbox]
        [-20037508.34, -20037508.34, 20037508.34, 20037508.34]
        """
        if isinstance(srs, (int, str)):
            self.srs = SRS(srs)
        else:
            self.srs = srs

        self.tile_size = tile_size
        self.origin = origin_from_string(origin)
        self.name = name

        if self.origin == 'ul':
            self.flipped_y_axis = True

        self.is_geodetic = is_geodetic

        self.stretch_factor = stretch_factor
        self.max_shrink_factor = max_shrink_factor

        if levels is None:
            self.levels = 20
        else:
            self.levels = levels

        if bbox is None:
            bbox = self._calc_bbox()
        self.bbox = bbox

        if res is None:
            factor = 2.0
            res = self._calc_res(factor=factor)
        elif res == 'sqrt2':
            if levels is None:
                self.levels = 40
            factor = math.sqrt(2)
            res = self._calc_res(factor=factor)
        elif is_float(res):
            factor = float(res)
            res = self._calc_res(factor=factor)

        self.levels = len(res)
        self.resolutions = NamedGridList(res)

        self.threshold_res = None
        if threshold_res:
            self.threshold_res = sorted(threshold_res)

        self.grid_sizes = self._calc_grids()

    def _calc_grids(self) -> NamedGridList:
        width = self.bbox[2] - self.bbox[0]
        height = self.bbox[3] - self.bbox[1]
        grids = []
        for idx, res in self.resolutions.items():
            # true division also counts a sub-pixel remainder at the edge,
            # round() drops float noise (e.g. sqrt2)
            x = max(math.ceil(round(width / res / self.tile_size[0], 6)), 1)
            y = max(math.ceil(round(height / res / self.tile_size[1], 6)), 1)
            grids.append((idx, (int(x), int(y))))
        return NamedGridList(grids)

    def _calc_bbox(self) -> BBOX:
        if self.is_geodetic:
            return -180.0, -90.0, 180.0, 90.0
        else:
            circum = 2 * math.pi * self.spheroid_a
            offset = circum / 2.0
            return -offset, -offset, offset, offset

    def _calc_res(self, factor: Optional[float] = None) -> list[float]:
        width = self.bbox[2] - self.bbox[0]
        height = self.bbox[3] - self.bbox[1]
        initial_res = max(width/self.tile_size[0], height/self.tile_size[1])
        if factor is None:
            return pyramid_res_level(initial_res, levels=self.levels)
        else:
            return pyramid_res_level(initial_res, factor, levels=self.levels)

    def resolution(self, level: str | int):
        """
        Returns the resolution of the `level` in units/pixel.

        :param level: the zoom level index (zero is top)

        >>> grid = TileGrid(SRS(900913))
        >>> '%.5f' % grid.resolution(0)
        '156543.03393'
        >>> '%.5f' % grid.resolution(1)
        '78271.51696'
        >>> '%.5f' % grid.resolution(4)
        '9783.93962'
        """
        return self.resolutions[level]

    def closest_level(self, res: float) -> int:
        """
        Returns the level index that offers the required resolution.

        :param res: the required resolution
        :returns: the level with the requested or higher resolution

        >>> grid = TileGrid(SRS(900913))
        >>> grid.stretch_factor = 1.1
        >>> l1_res = grid.resolution(1)
        >>> [grid.closest_level(x) for x in (320000.0, 160000.0, l1_res+50, l1_res, \
                                             l1_res-50, l1_res*0.91, l1_res*0.89, 8000.0)]
        [0, 0, 1, 1, 1, 1, 2, 5]
        """
        prev_l_res = self.resolutions[0]
        threshold = None
        thresholds = []
        if self.threshold_res:
            thresholds = self.threshold_res[:]
            threshold = thresholds.pop()
            # skip thresholds above first res
            while threshold > prev_l_res and thresholds:
                threshold = thresholds.pop()

        threshold_result = None
        for level, l_res in enumerate(self.resolutions.values()):
            if threshold and prev_l_res > threshold >= l_res:
                if res > threshold:
                    return level-1
                elif res >= l_res:
                    return level
                threshold = thresholds.pop() if thresholds else None

            if threshold_result is not None:
                # Use previous level that was within stretch_factor,
                # but only if this level res is smaller then res.
                # This fixes selection for resolutions that are closer together then stretch_factor.
                #
                if l_res < res:
                    return threshold_result

            if l_res <= res*self.stretch_factor:
                # l_res within stretch_factor
                # remember this level, check for thresholds or better res in next loop
                threshold_result = level
            prev_l_res = l_res
        return level

    def tile_coord_for_point(self, x: float, y: float, level: int) -> TileCoord:
        """
        Returns the tile id for the given point.

        >>> grid = TileGrid(SRS(900913))
        >>> grid.tile_coord_for_point(1000, 1000, 0)
        (0, 0, 0)
        >>> grid.tile_coord_for_point(1000, 1000, 1)
        (1, 1, 1)
        >>> grid = TileGrid(SRS(900913), tile_size=(512, 512))
        >>> grid.tile_coord_for_point(1000, 1000, 2)
        (2, 2, 2)
        """
        res = self.resolution(level)
        x = x - self.bbox[0]
        if self.flipped_y_axis:
            y = self.bbox[3] - y
        else:
            y = y - self.bbox[1]
        tile_x = x/float(res*self.tile_size[0])
        tile_y = y/float(res*self.tile_size[1])
        return (int(math.floor(tile_x)), int(math.floor(tile_y)), level)

    def flip_tile_coord(self, tile_coord: TileCoord) -> TileCoord:
        """
        Flip the tile coord on the y-axis. (Switch between bottom-left and top-left
        origin.)

        >>> grid = TileGrid(SRS(900913))
        >>> grid.flip_tile_coord((0, 1, 1))
        (0, 0, 1)
        >>> grid.flip_tile_coord((1, 3, 2))
        (1, 0, 2)
        """
        (x, y, z) = tile_coord
        return x, self.grid_sizes[z][1] - 1 - y, z

    def supports_access_with_origin(self, origin: str):
        if origin_from_string(origin) == self.origin:
            return True

        # check for each level if the top and bottom coordinates of the tiles
        # match the bbox of the grid. only in this case we can flip y-axis
        # without any issues

        # allow for some rounding errors in the _tiles_bbox calculations
        delta = max(abs(self.bbox[1]), abs(self.bbox[3])) / 1e12

        for level, grid_size in enumerate(self.grid_sizes.values()):
            level_bbox = self._tiles_bbox([(0, 0, level),
                                           (grid_size[0] - 1, grid_size[1] - 1, level)])

            if abs(self.bbox[1] - level_bbox[1]) > delta or abs(self.bbox[3] - level_bbox[3]) > delta:
                return False
        return True

    def origin_tile(self, level, origin):
        assert self.supports_access_with_origin(origin), 'tile origins are incompatible'
        tile = (0, 0, level)

        if origin_from_string(origin) == self.origin:
            return tile

        return self.flip_tile_coord(tile)

    def get_affected_tiles(self, bbox: BBOX, size: tuple[int, int], req_srs: Optional[_SRS] = None) \
            -> tuple[BBOX, tuple[int, int], list[TileCoord]]:
        """
        Get a list with all affected tiles for a bbox and output size.

        :returns: the bbox, the size and a list with tile coordinates, sorted row-wise
        :rtype: ``bbox, (xs, yz), [(x, y, z), ...]``

        >>> grid = TileGrid()
        >>> bbox = (-20037508.34, -20037508.34, 20037508.34, 20037508.34)
        >>> tile_size = (256, 256)
        >>> grid.get_affected_tiles(bbox, tile_size)
        ... #doctest: +NORMALIZE_WHITESPACE +ELLIPSIS
        ((-20037508.342789244, -20037508.342789244,\
          20037508.342789244, 20037508.342789244), (1, 1),\
          <generator object ...>)
        """
        src_bbox, level = self.get_affected_bbox_and_level(bbox, size, req_srs=req_srs)
        return self.get_affected_level_tiles(src_bbox, level)

    def get_affected_bbox_and_level(self, bbox: BBOX, size: tuple[int, int], req_srs: Optional[_SRS] = None):
        if req_srs and req_srs != self.srs:
            src_bbox = req_srs.transform_bbox_to(self.srs, bbox)
        else:
            src_bbox = bbox

        if not bbox_intersects(self.bbox, src_bbox):
            raise NoTiles()

        res = get_resolution(src_bbox, size)
        level = self.closest_level(res)

        if res > self.resolutions[0]*self.max_shrink_factor:
            raise NoTiles()

        return src_bbox, level

    def get_affected_level_tiles(self, bbox: BBOX, level: int) -> tuple[BBOX, tuple[int, int], list[TileCoord]]:
        """
        Get a list with all affected tiles for a `bbox` in the given `level`.
        :returns: the bbox, the size and a list with tile coordinates, sorted row-wise
        :rtype: ``bbox, (xs, yz), [(x, y, z), ...]``

        >>> grid = TileGrid()
        >>> bbox = (-20037508.34, -20037508.34, 20037508.34, 20037508.34)
        >>> grid.get_affected_level_tiles(bbox, 0)
        ... #doctest: +NORMALIZE_WHITESPACE +ELLIPSIS
        ((-20037508.342789244, -20037508.342789244,\
          20037508.342789244, 20037508.342789244), (1, 1),\
          <generator object ...>)
        """
        # remove 1/10 of a pixel so we don't get a tiles we only touch
        delta = self.resolutions[level] / 10.0
        x0, y0, _ = self.tile_coord_for_point(bbox[0] + delta, bbox[1] + delta, level)
        x1, y1, _ = self.tile_coord_for_point(bbox[2] - delta, bbox[3] - delta, level)
        try:
            return self._tile_iter(x0, y0, x1, y1, level)
        except IndexError:
            raise GridError('Invalid BBOX')

    def _tile_iter(self, x0, y0, x1, y1, level):
        xs = list(range(x0, x1+1))
        if self.flipped_y_axis:
            y0, y1 = y1, y0
            ys = list(range(y0, y1+1))
        else:
            ys = list(range(y1, y0-1, -1))

        ll = (xs[0], ys[-1], level)
        ur = (xs[-1], ys[0], level)

        abbox = self._tiles_bbox([ll, ur])
        return (abbox, (len(xs), len(ys)),
                _create_tile_list(xs, ys, level, self.grid_sizes[level]))

    def _tiles_bbox(self, tile_coords: list[TileCoord]) -> BBOX:
        """
        Returns the bbox of multiple tiles.
        The tiles should be ordered row-wise, bottom-up.

        :param tile_coords: ordered list of tiles
        :returns: the bbox of all tiles
        """
        ll_bbox = self.tile_bbox(tile_coords[0])
        ur_bbox = self.tile_bbox(tile_coords[-1])
        return merge_bbox(ll_bbox, ur_bbox)

    def tile_bbox(self, tile_coord: TileCoord, limit=False) -> BBOX:
        """
        Returns the bbox of the given tile.

        >>> grid = TileGrid(SRS(900913))
        >>> [round(x, 2) for x in grid.tile_bbox((0, 0, 0))]
        [-20037508.34, -20037508.34, 20037508.34, 20037508.34]
        >>> [round(x, 2) for x in grid.tile_bbox((1, 1, 1))]
        [0.0, 0.0, 20037508.34, 20037508.34]
        """
        x, y, z = tile_coord
        res = self.resolution(z)

        x0 = self.bbox[0] + round(x * res * self.tile_size[0], 12)
        x1 = x0 + round(res * self.tile_size[0], 12)

        if self.flipped_y_axis:
            y1 = self.bbox[3] - round(y * res * self.tile_size[1], 12)
            y0 = y1 - round(res * self.tile_size[1], 12)
        else:
            y0 = self.bbox[1] + round(y * res * self.tile_size[1], 12)
            y1 = y0 + round(res * self.tile_size[1], 12)

        if limit:
            return (
                max(x0, self.bbox[0]),
                max(y0, self.bbox[1]),
                min(x1, self.bbox[2]),
                min(y1, self.bbox[3])
            )

        return x0, y0, x1, y1

    def limit_tile(self, tile_coord: TileCoord) -> Optional[TileCoord]:
        """
        Check if the `tile_coord` is in the grid.

        :returns: the `tile_coord` if it is within the ``grid``,
                  otherwise ``None``.

        >>> grid = TileGrid(SRS(900913))
        >>> grid.limit_tile((-1, 0, 2)) is None
        True
        >>> grid.limit_tile((1, 2, 1)) is None
        True
        >>> grid.limit_tile((1, 2, 2))
        (1, 2, 2)
        """
        x, y, z = tile_coord
        if isinstance(z, str):
            if z not in self.grid_sizes:
                return None
        elif z < 0 or z >= self.levels:
            return None
        grid = self.grid_sizes[z]
        if x < 0 or y < 0 or x >= grid[0] or y >= grid[1]:
            return None
        return x, y, z

    def __repr__(self):
        return '%s(%r, (%.4f, %.4f, %.4f, %.4f),...)' % (
            self.__class__.__name__, self.srs, self.bbox[0], self.bbox[1], self.bbox[2], self.bbox[3])

    def is_subset_of(self, other: 'TileGrid') -> bool:
        """
        Returns ``True`` if every tile in `self` is present in `other`.
        Tile coordinates might differ and `other` may contain more
        tiles (more levels, larger bbox).
        """
        if self.srs != other.srs:
            return False

        if self.tile_size != other.tile_size:
            return False

        # check if all level tiles from self align with (affected)
        # tiles from other
        for self_level, self_level_res in self.resolutions.items():
            level_size = (
                self.grid_sizes[self_level][0] * self.tile_size[0],
                self.grid_sizes[self_level][1] * self.tile_size[1]
            )
            level_bbox = self._tiles_bbox([
                (0, 0, int(str(self_level))),
                (self.grid_sizes[self_level][0] - 1, self.grid_sizes[self_level][1] - 1, int(str(self_level)))
            ])

            try:
                bbox, level = other.get_affected_bbox_and_level(level_bbox, level_size)
            except NoTiles:
                return False
            try:
                bbox, grid_size, tiles = other.get_affected_level_tiles(level_bbox, level)
            except GridError:
                return False

            if other.resolution(level) != self_level_res:
                return False
            if not bbox_equals(bbox, level_bbox):
                return False

        return True


def is_float(x: Any) -> TypeGuard[float]:
    try:
        float(x)
        return True
    except TypeError:
        return False


class RegisteredTileMatrixSet(NamedTuple):
    id: str
    srs_codes: tuple[str, ...]
    well_known_scale_set: str
    top_left: tuple[float, float]
    cell_size: float
    matrix_size: tuple[int, int]
    max_levels: int

    @property
    def uri(self) -> str:
        return f"http://www.opengis.net/def/tilematrixset/OGC/1.0/{self.id}"


# https://github.com/opengeospatial/2D-Tile-Matrix-Set/tree/master/registry/json
REGISTERED_TILE_MATRIX_SETS = (
    RegisteredTileMatrixSet(
        "WebMercatorQuad", tuple(sorted(WEBMERCATOR_EPSG)),
        "http://www.opengis.net/def/wkss/OGC/1.0/GoogleMapsCompatible",
        (-20037508.3427892, 20037508.3427892), 156543.033928041, (1, 1), 25),
    RegisteredTileMatrixSet(
        "WorldCRS84Quad", ("EPSG:4326", "CRS:84", "OGC:CRS84"),
        "http://www.opengis.net/def/wkss/OGC/1.0/GoogleCRS84Quad",
        (-180, 90), 0.703125, (2, 1), 24),
    RegisteredTileMatrixSet(
        "WorldMercatorWGS84Quad", ("EPSG:3395",),
        "http://www.opengis.net/def/wkss/OGC/1.0/WorldMercatorWGS84",
        (-20037508.3427892, 20037508.3427892), 156543.033928041, (1, 1), 25),
)


def registered_ogc_tile_matrix_set(tile_grid: TileGrid) -> Optional[RegisteredTileMatrixSet]:
    if tile_grid.origin != "ul" or tuple(tile_grid.tile_size) != (256, 256) or not tile_grid.levels:
        return None
    close = math.isclose
    # half a pixel at the finest level, so hand-rounded bboxes like ±20037508.34 still match
    origin_tol = 0.5 * tile_grid.resolutions[tile_grid.levels - 1]
    for reg in REGISTERED_TILE_MATRIX_SETS:
        if (tile_grid.srs.srs_code not in reg.srs_codes
                or tile_grid.levels > reg.max_levels
                or not all(close(a, b, rel_tol=0, abs_tol=origin_tol)
                           for a, b in zip((tile_grid.bbox[0], tile_grid.bbox[3]), reg.top_left))):
            continue
        if all(
            tuple(tile_grid.grid_sizes[level]) == (reg.matrix_size[0] << level, reg.matrix_size[1] << level)
            and close(tile_grid.resolutions[level], reg.cell_size / (1 << level), rel_tol=1e-8)
            for level in range(tile_grid.levels)
        ):
            return reg
    return None


def tile_grid_to_ogc_tile_matrix_set(tile_grid: TileGrid,
                                     id: str,
                                     title: Optional[str],
                                     uri: Optional[str] = None,
                                     well_known_scale_set: Optional[str] = None):

    srs = tile_grid.srs
    if srs.srs_code == "EPSG:4326":
        srs = SRS("OGC:CRS84")
    elif srs.srs_code == "EPSG:900913":
        srs = SRS("EPSG:3857")
    tms = {
        "id": id,
        "title": title,
        "crs": srs.to_ogc_url()
    }
    if uri:
        tms["uri"] = uri
    if well_known_scale_set:
        tms["wellKnownScaleSet"] = well_known_scale_set

    tile_matrices = []
    for level in range(tile_grid.levels):
        cell_size = tile_grid.resolutions[level]
        corner_of_origin = "topLeft" if tile_grid.origin == "ul" else "bottomLeft"
        if tile_grid.origin == "ul":
            point_of_origin = [tile_grid.bbox[0], tile_grid.bbox[3]]
        else:
            point_of_origin = [tile_grid.bbox[0], tile_grid.bbox[1]]
        if srs.is_axis_order_ne:
            point_of_origin = [point_of_origin[1], point_of_origin[0]]
        tile_width = tile_grid.tile_size[0]
        tile_height = tile_grid.tile_size[1]
        matrix_width = tile_grid.grid_sizes[level][0]
        matrix_height = tile_grid.grid_sizes[level][1]
        tm = {
            "id": str(level),
            "cellSize": cell_size,
            "scaleDenominator": res_to_ogc_scale(cell_size),
            "cornerOfOrigin": corner_of_origin,
            "pointOfOrigin": point_of_origin,
            "matrixWidth": matrix_width,
            "matrixHeight": matrix_height,
            "tileWidth": tile_width,
            "tileHeight": tile_height,
        }
        tile_matrices.append(tm)

    tms["tileMatrices"] = tile_matrices

    return tms
