import os
from typing import Iterable, Optional
from weakref import finalize

from .main import checktype, PDCError, ctrace
from .object import Object
from .region import Region
from pdc.cpdc cimport pdcid_t
from pdc.main cimport malloc_or_memerr
cimport pdc.cpdc as cpdc
from cpython.mem cimport PyMem_Free as free


_FAIL_ID = 0xFFFFFFFFFFFFFFFF


def _encode_path(path) -> bytes:
    checktype(path, 'graph path', str, os.PathLike)
    # The server re-opens the same path, and its working directory may differ.
    return os.fsencode(os.path.abspath(path))


def _encode_name(value, name) -> bytes:
    checktype(value, name, str)
    if not value:
        raise ValueError(f'{name} must not be empty')
    return value.encode('utf-8')


def _region_id(region, obj):
    checktype(region, 'region', Region)
    region_id, _ = region._construct_with(obj.dims)
    return region_id


def _close_region(pdcid_t region_id):
    rtn = cpdc.PDCregion_close(region_id)
    ctrace('region_close', rtn, region_id)


class _Graph:
    '''
    Shared lifetime handling for TransformGraph and AnalysisGraph.

    :meta private:
    '''

    def __init__(self, path, kind):
        cpath = _encode_path(path)
        self.path = os.path.abspath(path)
        self._id = self._create(cpath)
        # PDCtf_dg_json_create's error path returns FAIL cast to pdcid_t rather than 0.
        if self._id == 0 or self._id == _FAIL_ID:
            raise PDCError(
                f'could not load {kind} graph {self.path!r}: the file is unreadable, the JSON is invalid, '
                'or it names a function this PDC build does not provide (see the PDC log)'
            )
        self._finalizer = finalize(self, type(self)._close_id, self._id)

    @property
    def closed(self) -> bool:
        '''
        True once :meth:`close` has been called.
        '''
        return not self._finalizer.alive

    def _check_open(self):
        if self.closed:
            raise PDCError('graph is closed')

    def close(self):
        '''
        Free the client-side graph handle.

        Attachments are sent to the server with the next transfer of a matching region, so close the
        graph only after the attached regions have been written. Data and attachments the server
        already has are not affected. Closing twice does nothing.
        '''
        self._finalizer()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()
        return False


class TransformGraph(_Graph):
    '''
    | An in-flight transformation graph (PDC TF), loaded from a JSON file.
    |
    | The graph's states are representations of the data (for example ``raw`` and ``compressed``) and its
      functions convert between them. After a graph is attached to an object, the server runs the
      functions on the way to storage when data is written and inverts them when it is read, so the
      client always reads back what it wrote.
    |
    | The JSON file, and any shared library it names in ``lib_path``, must be readable at the same path on
      the server. Relative paths are made absolute.
    | See the PDC documentation (pdc_tf_docs) for the JSON format and the built-in functions.

    Usage::

        with pdc.TransformGraph('zfp.json') as graph:
            graph.attach(obj, 'raw', 'compressed', pdc.region[0:100])
            obj.set_data(data, pdc.region[0:100]).wait()
        obj.get_data(pdc.region[0:100]).wait()  # decompressed on the server

    :param path: path to the graph's JSON file
    :raises PDCError: if the graph cannot be loaded, for example because it names a built-in function
        that was not compiled into PDC.  Some PDC versions abort the process instead.
    '''

    def __init__(self, path):
        super().__init__(path, 'transformation')

    @staticmethod
    def _create(bytes cpath):
        cdef pdcid_t id = cpdc.PDCtf_dg_json_create(cpath)
        ctrace('tf_dg_json_create', id, cpath)
        return id

    @staticmethod
    def _close_id(pdcid_t id):
        rtn = cpdc.PDCtf_close_dg(id)
        ctrace('tf_close_dg', rtn, id)
        if rtn != 0:
            raise PDCError('failed to close transformation graph')

    def attach(self, obj:Object, client_state:str, store_state:str, region:Optional[Region]=None):
        '''
        | Route writes and reads of an object through this graph.
        | Attach before the first write: the attachment is sent to the server with the next write of a
          matching region, and data written before it is stored as-is.

        :param Object obj: the object to attach to.  Its type must be set.
        :param str client_state: the graph state of the data in client memory
        :param str store_state: the graph state of the data on storage
        :param Region region: | the region of the object to attach to.  Only transfers of exactly this
                                region are transformed, so read it back with the same region.
                              | If None, every region written to the object goes through the graph.
        :raises PDCError: if the attach fails, for example because the region already has a graph
            attached.  State names are only checked by the server when it runs the graph.
        '''
        self._check_open()
        checktype(obj, 'object', Object)
        cclient = _encode_name(client_state, 'client state')
        cstore = _encode_name(store_state, 'store state')
        cdef pdcid_t region_id
        if region is None:
            rtn = cpdc.PDCtf_attach_to_obj(self._id, obj._id, cclient, cstore)
            ctrace('tf_attach_to_obj', rtn, self._id, obj._id, client_state, store_state)
        else:
            region_id = _region_id(region, obj)
            try:
                rtn = cpdc.PDCtf_attach_to_region(self._id, obj._id, region_id, cclient, cstore)
                ctrace('tf_attach_to_region', rtn, self._id, obj._id, region_id, client_state, store_state)
            finally:
                # PDC copies the region's offset and size, so the region is not needed afterwards.
                _close_region(region_id)
        if rtn != 0:
            raise PDCError(f'failed to attach transformation graph to object {obj.name!r}')

    def attach_all(self, objects:Iterable[Object], client_state:str, store_state:str):
        '''
        Attach this graph to every region of each object, as :meth:`attach` with no region does.

        :param objects: the objects to attach to
        :param str client_state: the graph state of the data in client memory
        :param str store_state: the graph state of the data on storage
        :raises PDCError: if attaching to any object fails.  Objects before it stay attached.
        '''
        self._check_open()
        objects = list(objects)
        for obj in objects:
            checktype(obj, 'object', Object)
        if not objects:
            return
        cclient = _encode_name(client_state, 'client state')
        cstore = _encode_name(store_state, 'store state')
        cdef pdcid_t *ids = <pdcid_t *> malloc_or_memerr(len(objects) * sizeof(pdcid_t))
        try:
            for i, obj in enumerate(objects):
                ids[i] = obj._id
            rtn = cpdc.PDCtf_attach_to_objs(self._id, ids, len(objects), cclient, cstore)
            ctrace('tf_attach_to_objs', rtn, self._id, [o._id for o in objects], client_state, store_state)
        finally:
            free(ids)
        if rtn != 0:
            raise PDCError('failed to attach transformation graph to all objects')

    def print_graph(self, to_file:bool=False):
        '''
        Print the graph in Graphviz DOT format, to stdout or, if ``to_file`` is true, to ``./graph.txt``.
        '''
        self._check_open()
        cpdc.PDCtf_print_dg(self._id, bool(to_file))

    def print_exec_path(self, from_state:str, to_state:str):
        '''
        Print the functions the server would run to move data from ``from_state`` to ``to_state``.
        '''
        self._check_open()
        cpdc.PDCtf_print_exec_path(self._id, _encode_name(from_state, 'from state'),
                                   _encode_name(to_state, 'to state'))


class AnalysisGraph(_Graph):
    '''
    | A region-analysis graph (PDC AN), loaded from a JSON file.
    |
    | The graph derives new data from existing objects: its transformations take one or more input states
      and produce output states, for example a vector magnitude computed from three components.
      Each persistent state is attached to a region of an object.  The server computes an output when
      its inputs are written (``eager``) or when it is first read (``lazy``), and stores it like any
      other object, so the client reads the result with :meth:`Object.get_data`.  There is no
      separate call to run the graph.
    |
    | The JSON file, and any shared library it names in ``lib_path``, must be readable at the same path on
      the server. Relative paths are made absolute.
    | See the PDC documentation (pdc_an_docs) for the JSON format and the built-in transformations.

    | Keep the graph open until you have finished reading the attached regions: with current PDC versions,
      transferring a region attached to a closed analysis graph crashes the client.

    Usage::

        with pdc.AnalysisGraph('vector_magnitude.json') as graph:
            for state, obj in (('vx', vx), ('vy', vy), ('vz', vz), ('magnitude', mag)):
                graph.attach(state, obj)
            for obj, data in ((vx, x), (vy, y), (vz, z)):
                obj.set_data(data).wait()
            magnitude = mag.get_data().wait()

    :param path: path to the graph's JSON file
    :raises PDCError: if the graph cannot be loaded
    '''

    def __init__(self, path):
        super().__init__(path, 'analysis')

    @staticmethod
    def _create(bytes cpath):
        cdef pdcid_t id = cpdc.PDCan_dg_json_create(cpath)
        ctrace('an_dg_json_create', id, cpath)
        return id

    @staticmethod
    def _close_id(pdcid_t id):
        rtn = cpdc.PDCan_close_dg(id)
        ctrace('an_close_dg', rtn, id)
        if rtn != 0:
            raise PDCError('failed to close analysis graph')

    def attach(self, state:str, obj:Object, region:Optional[Region]=None):
        '''
        | Back a state of this graph with a region of an object.
        | Every state taking part in one computation must be attached with the same region (same offset
          and size), since the server matches inputs and outputs by region.
        | The attachment is sent to the server with the next transfer of a matching region.

        :param str state: the state name, as declared in the graph's JSON
        :param Object obj: the object backing the state
        :param Region region: the region of the object backing the state.  Defaults to the whole object.
        :raises PDCError: if ``state`` is not a state of this graph or the attach fails
        '''
        self._check_open()
        cstate = _encode_name(state, 'state')
        checktype(obj, 'object', Object)
        cdef pdcid_t region_id = _region_id(region if region is not None else Region(slice(None)), obj)
        try:
            rtn = cpdc.PDCan_attach_to_region(self._id, cstate, obj._id, region_id)
            ctrace('an_attach_to_region', rtn, self._id, state, obj._id, region_id)
        finally:
            # PDC copies the region's offset and size, so the region is not needed afterwards.
            _close_region(region_id)
        if rtn != 0:
            raise PDCError(f'failed to attach state {state!r} to object {obj.name!r}')
