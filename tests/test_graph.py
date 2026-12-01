import json
import os
import shutil
import subprocess
import uuid

import numpy as np
import pytest

import pdc
from pdc import AnalysisGraph, PDCError, TransformGraph, region


@pytest.fixture(scope='module')
def funcs_lib(tmp_path_factory):
    '''Compile graph_test_funcs.c, the external functions the graphs below use.'''
    pdc_dir = os.environ.get('PDC_DIR')
    cc = shutil.which(os.environ.get('CC', 'cc'))
    if not pdc_dir or not cc:
        pytest.skip('needs PDC_DIR and a C compiler to build the external test functions')
    src = os.path.join(os.path.dirname(__file__), 'graph_test_funcs.c')
    lib = tmp_path_factory.mktemp('graph_funcs') / 'libgraph_test_funcs.so'
    subprocess.run([cc, '-shared', '-fPIC', '-I', os.path.join(pdc_dir, 'include'), '-o', str(lib), src],
                   check=True)
    return str(lib)


def unique(name):
    return f'{name}_{uuid.uuid4().hex[:8]}'


def write_json(directory, data):
    path = directory / f'{data["name"]}.json'
    path.write_text(json.dumps(data))
    return str(path)


def plus_one_graph(directory, lib):
    '''client --test_add_one--> stored --test_sub_one--> client'''
    return write_json(directory, {
        'name': 'plus_one',
        'lib_path': lib,
        'states': [{'name': 'client'}, {'name': 'stored'}],
        'functions': [
            {'name': 'test_add_one', 'device': 'CPU', 'location': 'external',
             'input_state': 'client', 'output_state': 'stored'},
            {'name': 'test_sub_one', 'device': 'CPU', 'location': 'external',
             'input_state': 'stored', 'output_state': 'client'},
        ],
    })


def sum_graph(directory, lib, trigger='eager', log=None, persistence='persistent'):
    '''total = a + b'''
    params = {'params': str(log)} if log else {}
    return write_json(directory, {
        'name': f'sum_{trigger}_{persistence}',
        'lib_path': lib,
        'states': [
            {'name': 'a', 'persistence': 'persistent'},
            {'name': 'b', 'persistence': 'persistent'},
            {'name': 'total', 'persistence': persistence, 'trigger': trigger},
        ],
        'transformations': [
            {'name': 'test_sum', 'device': 'CPU', 'location': 'external',
             'inputs': ['a', 'b'], 'outputs': ['total'], **params},
        ],
    })


def int_objects(*names, length=8):
    cont = pdc.Container(unique('graph_cont'))
    prop = pdc.Object.Properties(dims=(length,), type=pdc.Type.INT32)
    return [cont.create_object(unique(n), prop) for n in names]


def calls(log):
    return log.read_text().split() if log.exists() else []


# Transformation graphs (PDC TF)
# With PDC's server cache enabled (the default), the server applies a
# transformation when it flushes the region to storage, and serves reads of
# cached regions directly, so like PDC's own transformation tests these check
# that data written through a graph reads back unchanged.

def test_transform_region_round_trip(tmp_path, funcs_lib):
    (obj,) = int_objects('tf_region')
    data = np.arange(8, dtype=np.int32)
    with TransformGraph(plus_one_graph(tmp_path, funcs_lib)) as graph:
        graph.attach(obj, 'client', 'stored', region[0:8])
        obj.set_data(data, region[0:8]).wait()
        assert np.array_equal(obj.get_data(region[0:8]).wait(), data)


def test_transform_next_to_untransformed_region(tmp_path, funcs_lib):
    (obj,) = int_objects('tf_partial')
    data = np.arange(8, dtype=np.int32)
    with TransformGraph(plus_one_graph(tmp_path, funcs_lib)) as graph:
        graph.attach(obj, 'client', 'stored', region[0:4])
        obj.set_data(data[:4], region[0:4]).wait()
        obj.set_data(data[4:], region[4:8]).wait()
        assert np.array_equal(obj.get_data(region[0:4]).wait(), data[:4])
        assert np.array_equal(obj.get_data(region[4:8]).wait(), data[4:])


def test_transform_whole_object(tmp_path, funcs_lib):
    (obj,) = int_objects('tf_obj')
    data = np.arange(8, dtype=np.int32)
    with TransformGraph(plus_one_graph(tmp_path, funcs_lib)) as graph:
        graph.attach(obj, 'client', 'stored')
        obj.set_data(data[:4], region[0:4]).wait()
        obj.set_data(data[4:], region[4:8]).wait()
        assert np.array_equal(obj.get_data(region[0:4]).wait(), data[:4])
        assert np.array_equal(obj.get_data(region[4:8]).wait(), data[4:])


def test_transform_attach_all(tmp_path, funcs_lib):
    objects = int_objects('tf_all_a', 'tf_all_b')
    with TransformGraph(plus_one_graph(tmp_path, funcs_lib)) as graph:
        graph.attach_all(objects, 'client', 'stored')
        for i, obj in enumerate(objects):
            obj.set_data(np.full(8, i, dtype=np.int32)).wait()
        for i, obj in enumerate(objects):
            assert np.array_equal(obj.get_data().wait(), np.full(8, i, dtype=np.int32))


def test_transform_region_can_only_be_attached_once(tmp_path, funcs_lib):
    (obj,) = int_objects('tf_twice')
    with TransformGraph(plus_one_graph(tmp_path, funcs_lib)) as graph:
        graph.attach(obj, 'client', 'stored', region[0:8])
        with pytest.raises(PDCError, match='failed to attach'):
            graph.attach(obj, 'client', 'stored', region[0:8])


def test_transform_builtin_zfp(tmp_path):
    path = write_json(tmp_path, {
        'name': 'zfp',
        'states': [{'name': 'decompressed'}, {'name': 'compressed'}],
        'functions': [
            {'name': 'zfp_compress', 'device': 'CPU', 'location': 'builtin',
             'input_state': 'decompressed', 'output_state': 'compressed'},
            {'name': 'zfp_decompress', 'device': 'CPU', 'location': 'builtin',
             'input_state': 'compressed', 'output_state': 'decompressed'},
        ],
    })
    try:
        graph = TransformGraph(path)
    except PDCError:
        pytest.skip('PDC was built without ZFP')
    cont = pdc.Container(unique('graph_cont'))
    obj = cont.create_object(unique('tf_zfp'), pdc.Object.Properties(dims=(256,), type=pdc.Type.DOUBLE))
    data = np.sin(np.linspace(0, 10, 256))
    with graph:
        graph.attach(obj, 'decompressed', 'compressed', region[0:256])
        obj.set_data(data, region[0:256]).wait()
        assert np.allclose(obj.get_data(region[0:256]).wait(), data)


# Analysis graphs (PDC AN)

@pytest.mark.parametrize('trigger', ['eager', 'lazy'])
def test_analysis_sum(tmp_path, funcs_lib, trigger):
    log = tmp_path / 'calls.log'
    a, b, total = int_objects('an_a', 'an_b', 'an_total')
    with AnalysisGraph(sum_graph(tmp_path, funcs_lib, trigger, log)) as graph:
        for state, obj in (('a', a), ('b', b), ('total', total)):
            graph.attach(state, obj)
        a.set_data(np.arange(8, dtype=np.int32)).wait()
        b.set_data(np.arange(8, dtype=np.int32) * 10).wait()
        # eager runs on the write of the last input, lazy on the first read
        assert calls(log) == (['test_sum'] if trigger == 'eager' else [])
        assert np.array_equal(total.get_data().wait(), np.arange(8, dtype=np.int32) * 11)
        assert calls(log) == ['test_sum']
        # later reads come from storage
        assert np.array_equal(total.get_data().wait(), np.arange(8, dtype=np.int32) * 11)
        assert calls(log) == ['test_sum']


def test_analysis_region(tmp_path, funcs_lib):
    a, b, total = int_objects('an_reg_a', 'an_reg_b', 'an_reg_total')
    with AnalysisGraph(sum_graph(tmp_path, funcs_lib)) as graph:
        for state, obj in (('a', a), ('b', b), ('total', total)):
            graph.attach(state, obj, region[2:6])
        a.set_data(np.array([1, 2, 3, 4], dtype=np.int32), region[2:6]).wait()
        b.set_data(np.array([10, 20, 30, 40], dtype=np.int32), region[2:6]).wait()
        assert np.array_equal(total.get_data(region[2:6]).wait(), [11, 22, 33, 44])


def test_analysis_builtin_vector_magnitude(tmp_path):
    path = write_json(tmp_path, {
        'name': 'vector_magnitude',
        'states': [
            {'name': 'vx', 'persistence': 'persistent'},
            {'name': 'vy', 'persistence': 'persistent'},
            {'name': 'vz', 'persistence': 'persistent'},
            {'name': 'magnitude', 'persistence': 'persistent', 'trigger': 'eager'},
        ],
        'transformations': [
            {'name': 'vector_magnitude', 'device': 'CPU', 'location': 'builtin',
             'inputs': ['vx', 'vy', 'vz'], 'outputs': ['magnitude']},
        ],
    })
    cont = pdc.Container(unique('graph_cont'))
    floats = pdc.Object.Properties(dims=(16,), type=pdc.Type.FLOAT)
    components = {s: cont.create_object(unique(s), floats) for s in ('vx', 'vy', 'vz')}
    magnitude = cont.create_object(unique('magnitude'), pdc.Object.Properties(dims=(16,), type=pdc.Type.DOUBLE))
    rng = np.random.default_rng(0)
    values = {s: rng.random(16, dtype=np.float32) for s in components}
    with AnalysisGraph(path) as graph:
        for state, obj in components.items():
            graph.attach(state, obj)
        graph.attach('magnitude', magnitude)
        for state, obj in components.items():
            obj.set_data(values[state]).wait()
        expected = np.sqrt(sum(v.astype(np.float64) ** 2 for v in values.values()))
        assert np.allclose(magnitude.get_data().wait(), expected)


def test_analysis_read_after_close(tmp_path, funcs_lib):
    a, b, total = int_objects('an_closed_a', 'an_closed_b', 'an_closed_total')
    with AnalysisGraph(sum_graph(tmp_path, funcs_lib)) as graph:
        for state, obj in (('a', a), ('b', b), ('total', total)):
            graph.attach(state, obj)
        a.set_data(np.arange(8, dtype=np.int32)).wait()
        b.set_data(np.arange(8, dtype=np.int32)).wait()
    assert np.array_equal(total.get_data().wait(), np.arange(8, dtype=np.int32) * 2)
    assert np.array_equal(a.get_data().wait(), np.arange(8, dtype=np.int32))


def test_analysis_over_existing_data(tmp_path, funcs_lib):
    '''Inputs written before the graph exists, then the output is read: the server computes it then.'''
    a, b, total = int_objects('an_late_a', 'an_late_b', 'an_late_total')
    a.set_data(np.arange(8, dtype=np.int32)).wait()
    b.set_data(np.full(8, 5, dtype=np.int32)).wait()
    with AnalysisGraph(sum_graph(tmp_path, funcs_lib, trigger='lazy')) as graph:
        for state, obj in (('a', a), ('b', b), ('total', total)):
            graph.attach(state, obj)
        assert np.array_equal(total.get_data().wait(), np.arange(8, dtype=np.int32) + 5)


def test_analysis_view(tmp_path, funcs_lib):
    '''A transient lazy output is a view: recomputed on every read, never stored.'''
    log = tmp_path / 'calls.log'
    a, b, total = int_objects('an_view_a', 'an_view_b', 'an_view_total')
    path = sum_graph(tmp_path, funcs_lib, trigger='lazy', log=log, persistence='transient')
    with AnalysisGraph(path) as graph:
        for state, obj in (('a', a), ('b', b), ('total', total)):
            graph.attach(state, obj)
        a.set_data(np.arange(8, dtype=np.int32)).wait()
        b.set_data(np.full(8, 10, dtype=np.int32)).wait()
        assert calls(log) == []
        assert np.array_equal(total.get_data().wait(), np.arange(8, dtype=np.int32) + 10)
        a.set_data(np.zeros(8, dtype=np.int32)).wait()
        assert np.array_equal(total.get_data().wait(), np.full(8, 10, dtype=np.int32))
        assert calls(log) == ['test_sum', 'test_sum']


def test_analysis_transient_eager_output_cannot_be_attached(tmp_path, funcs_lib):
    (obj,) = int_objects('an_transient_eager')
    path = sum_graph(tmp_path, funcs_lib, trigger='eager', persistence='transient')
    with AnalysisGraph(path) as graph:
        with pytest.raises(PDCError, match="state 'total'"):
            graph.attach('total', obj)


def test_analysis_unknown_state(tmp_path, funcs_lib):
    (obj,) = int_objects('an_unknown')
    with AnalysisGraph(sum_graph(tmp_path, funcs_lib)) as graph:
        with pytest.raises(PDCError, match="state 'nope'"):
            graph.attach('nope', obj)


# Loading, closing and argument checks for both graph types

@pytest.mark.parametrize('graph_type', [TransformGraph, AnalysisGraph])
def test_load_errors(tmp_path, graph_type):
    with pytest.raises(PDCError, match='could not load'):
        graph_type(tmp_path / 'missing.json')
    bad = tmp_path / 'bad.json'
    bad.write_text('{not json')
    with pytest.raises(PDCError, match='could not load'):
        graph_type(bad)


def test_unknown_builtin_fails_to_load(tmp_path):
    transform = write_json(tmp_path, {
        'name': 'unknown_tf',
        'states': [{'name': 'x'}, {'name': 'y'}],
        'functions': [
            {'name': 'no_such_function', 'device': 'CPU', 'location': 'builtin',
             'input_state': 'x', 'output_state': 'y'},
            {'name': 'no_such_function_inverse', 'device': 'CPU', 'location': 'builtin',
             'input_state': 'y', 'output_state': 'x'},
        ],
    })
    analysis = write_json(tmp_path, {
        'name': 'unknown_an',
        'states': [{'name': 'x', 'persistence': 'persistent'}, {'name': 'y', 'persistence': 'persistent'}],
        'transformations': [
            {'name': 'no_such_function', 'device': 'CPU', 'location': 'builtin',
             'inputs': ['x'], 'outputs': ['y']},
        ],
    })
    with pytest.raises(PDCError, match='could not load'):
        TransformGraph(transform)
    with pytest.raises(PDCError, match='could not load'):
        AnalysisGraph(analysis)


def test_relative_path_is_made_absolute(tmp_path, funcs_lib, monkeypatch):
    plus_one_graph(tmp_path, funcs_lib)
    monkeypatch.chdir(tmp_path)
    with TransformGraph('plus_one.json') as graph:
        assert graph.path == str(tmp_path / 'plus_one.json')


@pytest.mark.parametrize('kind', ['transform', 'analysis'])
def test_closed_graph(tmp_path, funcs_lib, kind):
    (obj,) = int_objects('closed')
    if kind == 'transform':
        graph = TransformGraph(plus_one_graph(tmp_path, funcs_lib))
        attach = lambda: graph.attach(obj, 'client', 'stored')
    else:
        graph = AnalysisGraph(sum_graph(tmp_path, funcs_lib))
        attach = lambda: graph.attach('a', obj)
    assert not graph.closed
    with graph:
        pass
    assert graph.closed
    graph.close()
    with pytest.raises(PDCError, match='closed'):
        attach()


def test_argument_checks(tmp_path, funcs_lib):
    (obj,) = int_objects('args')
    with TransformGraph(plus_one_graph(tmp_path, funcs_lib)) as graph:
        with pytest.raises(TypeError):
            graph.attach('not an object', 'client', 'stored')
        with pytest.raises(ValueError):
            graph.attach(obj, '', 'stored')
        with pytest.raises(TypeError):
            graph.attach(obj, 'client', 'stored', (0, 8))
    with AnalysisGraph(sum_graph(tmp_path, funcs_lib)) as graph:
        with pytest.raises(TypeError):
            graph.attach('a', 'not an object')
    with pytest.raises(TypeError):
        TransformGraph(42)
