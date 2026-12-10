# This file is part of the MapProxy project.
# Copyright (C) 2015 Omniscale <http://omniscale.de>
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

from __future__ import print_function

import datetime
import glob
import json
import os
import runpy

import pytest
import yaml
from jsonschema.validators import Draft202012Validator

import mapproxy
from mapproxy.config import spec as config_spec
from mapproxy.config.loader import load_configuration_file
from mapproxy.config.validator import CustomValidator, validate, get_error_messages
from mapproxy.seed import spec as seed_spec
from mapproxy.util.ext.dictspec.spec import anything, one_of, recursive, type_spec


class TestValidator(object):
    def _test_conf(self, yaml_part=None):
        base = yaml.safe_load('''
            services:
                wms:
                    md:
                        title: MapProxy
            layers:
                - name: one
                  title: One
                  sources: [one_cache]
            caches:
                one_cache:
                    grids: [GLOBAL_MERCATOR]
                    sources: [one_source]
            sources:
                one_source:
                    type: wms
                    req:
                        url: http://localhost/service?
                        layers: one
        ''')
        if yaml_part is not None:
            base.update(yaml.safe_load(yaml_part))
        return base

    def test_valid_config(self):
        conf = self._test_conf()

        errors = validate(conf)
        assert errors == []

    def test_missing_layer_source(self):
        conf = self._test_conf()
        del conf['caches']['one_cache']

        errors = validate(conf)
        assert errors == [
            "Source 'one_cache' for layer 'one' not in cache or source section"
        ]

    def test_multiple_errors(self):
        conf = self._test_conf()
        del conf['caches']['one_cache']
        del conf['services']
        errors = validate(conf)
        assert errors == [
            "'services' is a required property in root",
            "Source 'one_cache' for layer 'one' not in cache or source section",
        ]

    def test_empty_layer_sources(self):
        conf = self._test_conf('''
            layers:
                - name: one
                  title: One
                  sources: []
        ''')

        errors = validate(conf)
        assert errors in [
            [
                "[] is too short in root.layers[0].sources"
            ],
            [
                "[] should be non-empty in root.layers[0].sources"
            ]
        ]

    def test_missing_cache_source(self):
        conf = self._test_conf()
        del conf['sources']['one_source']

        errors = validate(conf)
        assert errors == [
            "Source 'one_source' for cache 'one_cache' not found in config"
        ]

    def test_missing_layers_section(self):
        conf = self._test_conf()
        del conf['layers']

        errors = validate(conf)
        assert errors == [
            "'layers' is a required property in root"
        ]

    def test_missing_services_section(self):
        conf = self._test_conf()
        del conf['services']
        errors = validate(conf)
        assert errors == [
            "'services' is a required property in root"
        ]

    def test_tile_source(self):
        conf = self._test_conf('''
            layers:
                - name: one
                  title: One
                  tile_sources: [missing]
        ''')

        errors = validate(conf)
        assert errors == [
            "Tile source 'missing' for layer 'one' not in cache section"
        ]

    def test_missing_grid(self):
        conf = self._test_conf('''
            caches:
                one_cache:
                    grids: [MYGRID_OTHERGRID]
                    sources: []
            grids:
                MYGRID:
                    base: GLOBAL_GEODETIC
        ''')

        errors = validate(conf)
        assert errors == [
            "Grid 'MYGRID_OTHERGRID' for cache 'one_cache' not found in config"
        ]

    def test_misconfigured_wms_source(self):
        conf = self._test_conf()

        del conf['sources']['one_source']['req']['layers']

        errors = validate(conf)
        assert errors == [
            "Missing 'layers' for source 'one_source'"
        ]

    def test_misconfigured_mapserver_source_without_globals(self):
        conf = self._test_conf('''
            sources:
                one_source:
                    type: mapserver
                    req:
                        map: foo.map
                    mapserver:
                        binary: /foo/bar/baz
        ''')

        errors = validate(conf)
        assert errors == [
            'Could not find mapserver binary (/foo/bar/baz)'
        ]

        del conf['sources']['one_source']['mapserver']['binary']

        errors = validate(conf)
        assert errors == [
            "Missing mapserver binary for source 'one_source'"
        ]

        del conf['sources']['one_source']['mapserver']

        errors = validate(conf)
        assert errors == [
            "Missing mapserver binary for source 'one_source'"
        ]

    def test_misconfigured_mapserver_source_with_globals(self):
        conf = self._test_conf('''
            sources:
                one_source:
                    type: mapserver
                    req:
                        map: foo.map
            globals:
                mapserver:
                    binary: /foo/bar/baz
        ''')

        errors = validate(conf)
        assert errors == [
            'Could not find mapserver binary (/foo/bar/baz)'
        ]

        del conf['globals']['mapserver']['binary']

        errors = validate(conf)
        assert errors == [
            "Missing mapserver binary for source 'one_source'"
        ]

    def test_tagged_sources_with_layers(self):
        conf = self._test_conf('''
            caches:
                one_cache:
                    grids: [GLOBAL_MERCATOR]
                    sources: ['one_source:foo,bar']
        ''')

        errors = validate(conf)
        assert errors == [
            "Supported layers for source 'one_source' are 'one' but tagged source "
            "requested layers 'foo, bar'"
        ]

    def test_tagged_layer_sources_with_layers(self):
        conf = self._test_conf('''
            layers:
                - name: one
                  title: One
                  sources: ['one_source:foo,bar']
        ''')

        errors = validate(conf)
        assert errors == [
            "Supported layers for source 'one_source' are 'one' but tagged source "
            "requested layers 'foo, bar'"
        ]

    def test_tagged_layer_sources_without_layers(self):
        conf = self._test_conf('''
            layers:
                - name: one
                  title: One
                  sources: ['one_source:foo,bar']
        ''')

        del conf['sources']['one_source']['req']['layers']

        errors = validate(conf)
        assert errors == []

    def test_tagged_source_without_layers(self):
        conf = self._test_conf('''
            caches:
                one_cache:
                    grids: [GLOBAL_MERCATOR]
                    sources: ['one_source:foo,bar']
        ''')

        del conf['sources']['one_source']['req']['layers']

        errors = validate(conf)
        assert errors == []

    def test_tagged_source_with_colons(self):
        conf = self._test_conf('''
            caches:
                one_cache:
                    grids: [GLOBAL_MERCATOR]
                    sources: ['one_source:ns:foo,ns:bar']
        ''')

        del conf['sources']['one_source']['req']['layers']

        errors = validate(conf)
        assert errors == []

    def test_with_grouped_layer(self):
        conf = self._test_conf('''
            layers:
                - name: group
                  title: Group
                  layers:
                    - name: one
                      title: One
                      sources: [one_cache]
        ''')

        errors = validate(conf)
        assert errors == []

    def test_without_cache(self):
        conf = self._test_conf('''
            layers:
              - name: one
                title: One
                sources: [one_source]
        ''')

        errors = validate(conf)
        assert errors == []

    def test_mapserver_with_tagged_layers(self):
        conf = self._test_conf('''
            sources:
                one_source:
                    type: mapserver
                    req:
                        map: foo.map
                        layers: one
                    mapserver:
                        binary: /foo/bar/baz
            caches:
                one_cache:
                    grids: [GLOBAL_MERCATOR]
                    sources: ['one_source:foo,bar']
        ''')

        errors = validate(conf)
        assert errors == [
            'Could not find mapserver binary (/foo/bar/baz)',
            "Supported layers for source 'one_source' are 'one' but tagged source "
            "requested layers 'foo, bar'"
        ]

    def test_mapnik_with_tagged_layers(self):
        conf = self._test_conf('''
            sources:
                one_source:
                    type: mapnik
                    mapfile: foo.map
                    layers: one
            caches:
                one_cache:
                    grids: [GLOBAL_MERCATOR]
                    sources: ['one_source:foo,bar']
        ''')

        errors = validate(conf)
        assert errors == [
            "Supported layers for source 'one_source' are 'one' but tagged source "
            "requested layers 'foo, bar'"
        ]

    def test_tagged_layers_for_unsupported_source_type(self):
        conf = self._test_conf('''
            sources:
                one_source:
                    type: tile
                    url: http://localhost/tiles/
            caches:
                one_cache:
                    grids: [GLOBAL_MERCATOR]
                    sources: ['one_source:foo,bar']
        ''')

        errors = validate(conf)
        assert errors == [
            "Found tagged source 'one_source' in cache 'one_cache' but tagged sources "
            "only supported for 'wms, mapserver, mapnik' sources"
        ]

    def test_cascaded_caches(self):
        conf = self._test_conf('''
            caches:
                one_cache:
                    sources: [two_cache]
                two_cache:
                    grids: [GLOBAL_MERCATOR]
                    sources: ['one_source']
        ''')

        errors = validate(conf)
        assert errors == []

    def test_with_int_0_as_names_and_layers(self):
        conf = self._test_conf('''
            services:
                wms:
                    md:
                        title: MapProxy
            layers:
                - name: 0
                  title: One
                  sources: [0]
            caches:
                0:
                    grids: [GLOBAL_MERCATOR]
                    sources: [0]
            sources:
                0:
                    type: wms
                    req:
                        url: http://localhost/service?
                        layers: 0
        ''')

        errors = validate(conf)
        assert errors == []

    def test_band_merge_missing_source(self):
        conf = self._test_conf('''
            caches:
                one_cache:
                    sources:
                        l:
                            - source: dop
                              band: 1
                              factor: 0.4
                            - source: missing1
                              band: 2
                              factor: 0.2
                            - source: cache_missing_source
                              band: 2
                              factor: 0.2
                    grids: [GLOBAL_MERCATOR]
                cache_missing_source:
                    sources: [missing2]
                    grids: [GLOBAL_MERCATOR]

            sources:
                dop:
                    type: wms
                    req:
                        url: http://localhost/service?
                        layers: dop
        ''')

        errors = validate(conf)
        assert errors == [
            "Source 'missing1' for cache 'one_cache' not found in config",
            "Source 'missing2' for cache 'cache_missing_source' not found in config",
        ]

    def test_legacy_dict_layers(self):
        conf = self._test_conf('''
            layers:
                one:
                    title: One
                    sources: [missing]
        ''')

        errors = validate(conf)
        assert errors == [
            "Source 'missing' for layer 'one' not in cache or source section"
        ]

    def test_unnamed_group_layer(self):
        conf = self._test_conf('''
            layers:
                - title: Root
                  sources: [missing]
                  layers:
                    - name: one
                      title: One
                      sources: [one_cache]
        ''')

        errors = validate(conf)
        assert errors == [
            "Source 'missing' for layer 'None' not in cache or source section"
        ]

    def test_deprecated_option(self):
        conf = self._test_conf('''
            globals:
                image:
                    merge_method: composite
        ''')

        errors = validate(conf)
        assert errors == [
            'DEPRECATION: Deprecated, has no effect. in root.globals.image.merge_method'
        ]


@pytest.mark.parametrize('prop_schema,expected', [
    ({'type': 'string', 'deprecated': True},
     ['DEPRECATION: This option is deprecated. in root.a']),
    ({'type': 'string', 'deprecated': False}, []),
    ({'type': 'integer', 'deprecated': True},
     ['DEPRECATION: This option is deprecated. in root.a', "'x' is not of type 'integer' in root.a"]),
])
def test_deprecated_keyword(prop_schema, expected):
    schema = {'properties': {'a': prop_schema}}
    errors = get_error_messages(CustomValidator(schema=schema).iter_errors({'a': 'x'}))
    assert sorted(errors) == sorted(expected)


CONFIG_DIR = os.path.join(os.path.dirname(mapproxy.__file__), 'config')
REPO_DIR = os.path.dirname(os.path.dirname(mapproxy.__file__))

# load fresh copies: plugin tests register additional services/sources in the module level spec and schema
with open(os.path.join(CONFIG_DIR, 'config-schema.json')) as f:
    config_schema = json.load(f)
with open(os.path.join(CONFIG_DIR, 'seed-schema.json')) as f:
    seed_schema = json.load(f)
mapproxy_yaml_spec = runpy.run_path(config_spec.__file__)['mapproxy_yaml_spec']
seed_yaml_spec = runpy.run_path(seed_spec.__file__)['seed_yaml_spec']

# partial configurations (included via `base`) or configurations only used for seeding
PARTIAL_CONFIGS = {
    'mapproxy_export.yaml',
    'seed_mapproxy.yaml',
    'seed_timeouts_mapproxy.yaml',
    'util-conf-base-grids.yaml',
    'util-conf-overwrite.yaml',
}


def _schema_errors(schema, conf):
    return get_error_messages(Draft202012Validator(schema).iter_errors(conf))


def _corpus():
    files = sorted(glob.glob(os.path.join(os.path.dirname(mapproxy.__file__), 'test/system/fixture/*.yaml')))
    files += sorted(glob.glob(os.path.join(os.path.dirname(mapproxy.__file__), 'config_template/base_config/*.yaml')))
    files += sorted(glob.glob(os.path.join(REPO_DIR, 'doc/yaml/*.yaml')))
    files += sorted(glob.glob(os.path.join(REPO_DIR, 'doc/tutorial.yaml')))
    files += sorted(glob.glob(os.path.join(REPO_DIR, 'docker/mapproxy-example.yaml')))
    return [f for f in files if os.path.basename(f) not in PARTIAL_CONFIGS]


@pytest.mark.parametrize('schema', [config_schema, seed_schema], ids=['config', 'seed'])
def test_schema_is_valid(schema):
    Draft202012Validator.check_schema(schema)


@pytest.mark.filterwarnings('ignore:Environment variable')
@pytest.mark.parametrize('filename', _corpus(), ids=os.path.basename)
def test_example_configs_match_schema(filename):
    conf = load_configuration_file([os.path.basename(filename)], os.path.dirname(filename))
    if 'seeds' in conf or 'cleanups' in conf:
        conf.pop('__config_files__')
        assert _schema_errors(seed_schema, conf) == []
    else:
        assert _schema_errors(config_schema, conf) == []


def _spec_paths(spec, path=(), paths=None):
    """Return all key paths of a dictspec. `*` stands for arbitrary keys, `[]` for list items."""
    if paths is None:
        paths = set()
    if isinstance(spec, recursive):
        if spec.spec is not None:
            _spec_paths(spec.spec, path, paths)
    elif isinstance(spec, one_of):
        for sub in spec.specs:
            _spec_paths(sub, path, paths)
    elif isinstance(spec, type_spec):
        for sub in spec.specs.values():
            _spec_paths(sub, path, paths)
    elif isinstance(spec, list):
        if spec:
            _spec_paths(spec[0], path + ('[]',), paths)
    elif isinstance(spec, dict):
        for key, sub in spec.items():
            key_path = path + ('*' if isinstance(key, anything) else str(key),)
            paths.add(key_path)
            _spec_paths(sub, key_path, paths)
    return paths


def _schema_paths(root, node, path=(), paths=None, open_paths=None, refs=()):
    """Return key paths of a JSON schema (same notation as _spec_paths) and paths of open objects."""
    if paths is None:
        paths, open_paths = set(), set()
    if '$ref' in node:
        ref = node['$ref']
        if ref in refs:
            return paths, open_paths
        refs = refs + (ref,)
        node = root['$defs'][ref.split('/')[-1]]
    for key in ('anyOf', 'oneOf', 'allOf'):
        for sub in node.get(key, []):
            _schema_paths(root, sub, path, paths, open_paths, refs)
    if 'then' in node:
        _schema_paths(root, node['then'], path, paths, open_paths, refs)
    for key, sub in node.get('properties', {}).items():
        paths.add(path + (key,))
        _schema_paths(root, sub, path + (key,), paths, open_paths, refs)
    additional = node.get('additionalProperties', True)
    if isinstance(additional, dict):
        paths.add(path + ('*',))
        _schema_paths(root, additional, path + ('*',), paths, open_paths, refs)
    elif additional is True and node.get('type') in (None, 'object') and 'properties' in node:
        open_paths.add(path)
    if node.get('type') in (None, 'object') and not any(
            k in node for k in ('properties', 'additionalProperties', 'anyOf', 'oneOf', 'allOf', '$ref', 'then')):
        open_paths.add(path)  # free-form, e.g. `parts`
    if isinstance(node.get('items'), dict):
        _schema_paths(root, node['items'], path + ('[]',), paths, open_paths, refs)
    return paths, open_paths


# keys of the dictspec that are intentionally not allowed by the JSON schema
SPEC_PATHS_NOT_IN_SCHEMA = {
    # the code only accepts jpeg_quality, quantizer and tiff_compression (ImageOptionsConfiguration)
    'encoding_options.*',
}


@pytest.mark.parametrize('spec,schema', [
    (mapproxy_yaml_spec, config_schema),
    (seed_yaml_spec, seed_schema),
], ids=['config', 'seed'])
def test_schema_covers_spec(spec, schema):
    schema_paths, open_paths = _schema_paths(schema, schema)
    missing = []
    for path in sorted(_spec_paths(spec)):
        if path in schema_paths:
            continue
        if any(path[:i] in open_paths for i in range(len(path))):
            continue
        if any('.'.join(path).endswith(p) for p in SPEC_PATHS_NOT_IN_SCHEMA):
            continue
        missing.append('.'.join(path))
    assert missing == []


class TestSchema(object):
    def _errors(self, yaml_part):
        conf = yaml.safe_load('''
            services:
                wms:
            layers:
                - name: one
                  title: One
                  sources: [one_cache]
            caches:
                one_cache:
                    grids: [GLOBAL_MERCATOR]
                    sources: [one_source]
            sources:
                one_source:
                    type: wms
                    req:
                        url: http://localhost/service?
                        layers: one
        ''')
        conf.update(yaml.safe_load(yaml_part))
        return _schema_errors(config_schema, conf)

    def test_valid(self):
        assert self._errors('{}') == []

    @pytest.mark.parametrize('yaml_part,expected', [
        ('caches: {one_cache: {sources: [one_source], typo: 1}}', "('typo' was unexpected)"),
        ('caches: {one_cache: {sources: [one_source], cache: {type: foo}}}', "'foo' is not one of"),
        ('caches: {one_cache: {sources: [one_source], cache: {type: file, typo: 1}}}', "('typo' was unexpected)"),
        ('caches: {one_cache: {sources: [one_source], cache: {type: compact}}}', "'version' is a required property"),
        ('sources: {one_source: {type: wms, req: {url: x}, typo: 1}}', "('typo' was unexpected)"),
        ('sources: {one_source: {type: wms, req: {url: x}, wms_opts: {version: "1.2"}}}', "'1.2' is not one of"),
        ('sources: {one_source: {type: tile}}', "'url' is a required property"),
        ('grids: {g: {origin: foo}}', "'foo' is not one of"),
        ('grids: {g: {typo: 1}}', "('typo' was unexpected)"),
        ('layers: [{name: one, title: One, layers: [{name: two, title: Two, sources: [x], typo: 1}]}]',
         "('typo' was unexpected) in root.layers[0].layers[0]"),
        ('layers: [{name: one, sources: [x]}]', "'title' is a required property"),
        ('services: {wms: {versions: ["1.2.0"]}}', "'1.2.0' is not one of"),
        ('services: {wmts: {restful_fi_template: x}}', "('restful_fi_template' was unexpected)"),
        ('globals: {cache: {link_single_color_images: foo}}', "'foo' is not one of"),
        ('globals: {image: {formats: {custom: {encoding_options: {typo: 1}}}}}', "('typo' was unexpected)"),
        ('unknown_section: {}', "('unknown_section' was unexpected)"),
    ])
    def test_invalid(self, yaml_part, expected):
        errors = self._errors(yaml_part)
        assert any(expected in e for e in errors), errors

    @pytest.mark.parametrize('yaml_part', [
        # plugin source types are not known to the schema
        'sources: {one_source: {type: myplugin, foo: bar}}',
        'caches: {one_cache: {sources: {r: [{source: a, band: 0}], a: [{source: a, band: 2, factor: 0.25}]}}}',
        'caches: {one_cache: {sources: [one_source], link_single_color_images: false}}',
        'caches: {one_cache: {sources: [one_source], refresh_before: {time: 2010-10-21T12:35:00}}}',
        'sources: {one_source: {type: wms, req: {url: x}, on_error: {500: {response: transparent}, '
        'other: {response: [255, 0, 0]}}}}',
        'layers: {one: {title: One, sources: [one_cache]}}',
        'services: {demo: {}, kml: , tms: , wmts: , ogcapi: , wms: {max_output_pixels: 1000000}}',
        'globals: ',
        'grids: {g: {base: GLOBAL_WEBMERCATOR, origin: NW, res_factor: sqrt2}}',
    ])
    def test_valid_edge_cases(self, yaml_part):
        assert self._errors(yaml_part) == []

    def test_inspire_dates(self):
        assert self._errors('''
            services:
                wms:
                    inspire_md:
                        type: embedded
                        resource_locators: [{url: x, media_type: y}]
                        temporal_reference: {date_of_creation: 2015-05-01}
                        conformities: [{title: t, date_of_publication: 2010-12-08,
                                        resource_locators: [{url: x, media_type: y}], degree: notEvaluated}]
                        metadata_points_of_contact: [{organisation_name: Acme, email: a@example.org}]
                        mandatory_keywords: [infoMapAccessService]
                        metadata_date: 2015-07-23
                        languages: {default: eng}
        ''') == []
        assert isinstance(yaml.safe_load('d: 2015-07-23')['d'], datetime.date)

    def test_seed_schema(self):
        errors = _schema_errors(seed_schema, yaml.safe_load('''
            seeds:
                s: {caches: [c], levels: {to: 10}, refresh_before: {days: 1}, typo: 1}
            cleanups:
                c: {caches: [c], remove_before: {time: 2010-10-21T12:35:00}, levels: [1, 2]}
        '''))
        assert len(errors) == 1 and "('typo' was unexpected)" in errors[0]
