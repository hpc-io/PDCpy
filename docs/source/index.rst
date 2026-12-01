Welcome to PDCpy's documentation!
==========================================

Proactive Data Containers (PDC) software provides an object-centric API and a runtime system with a set of data object management services. These services allow placing data in the memory and storage hierarchy, performing data movement asynchronously, and providing scalable metadata operations to find data objects.
More information and publications of PDC is available at https://sdm.lbl.gov/pdc

.. toctree::
   :maxdepth: 2
   :caption: Contents:

Main APIs
=========

Thoughout the documentation, you may see the following types used when an integer must be in a certain range:

===========  =================
type name    range
===========  =================
int32        -2**31 to 2**31-1
uint32       0 to 2**32-1
uint64       0 to 2**64-1
===========  =================

These bounds are checked at runtime and will result in an OverflowError if they are exceeded.

.. automodule:: pdc
   :imported-members:
   :members: KVTags, PDCError, init, ready, ServerContext
   :undoc-members:
   :exclude-members: tag_types, tag_types_union

   .. autoclass:: Type
      :members: as_numpy_type, from_numpy_type
      :show-inheritance:

      .. autoattribute:: INT32
         :annotation: 
         
         A 32-bit signed integer.

      .. autoattribute:: UINT32
         :annotation: 
         
         A 32-bit unsigned integer.
      
      .. autoattribute:: FLOAT
         :annotation: 
         
         A 32-bit floating point number.
      
      .. autoattribute:: DOUBLE
         :annotation: 
         
         A 64-bit floating point number.
            
      .. autoattribute:: INT64
         :annotation: 
         
         A 64-bit signed integer.
      
      .. autoattribute:: UINT64
         :annotation: 
         
         A 64-bit unsigned integer.
      
      .. autoattribute:: INT16
         :annotation: 
         
         A 16-bit signed integer.
      
      .. autoattribute:: INT8
         :annotation: 
         
         An 8-bit signed integer.

Containers
==========
Example of creating a container:

.. code-block:: python
   :linenos:

   import pdc

   with pdc.ServerContext() as _:
      #make a container.  The container is persistent by default.
      cont = pdc.Container('persistent_cont')

      #make a transient container, it will be deleted when the pdc server is closed
      cont2 = pdc.Container('transient_cont', lifetime=pdc.Container.Lifetime.TRANSIENT)

.. automodule:: pdc
   :noindex:
   :imported-members:
   :exclude-members: containers_by_id, Container
   :members: all_local_containers

   .. autoclass:: Container
      :members:
      :exclude-members: Lifetime
      
      .. autoclass:: pdc.Container.Lifetime
         :show-inheritance:

         .. autoattribute:: pdc.Container.Lifetime.PERSISTENT
            :annotation:

            The container and all objects in it will persist across server restarts.
         
         .. autoattribute:: pdc.Container.Lifetime.TRANSIENT
            :annotation:

            The container and all objects in it will be deleted when the server restarts.

Objects
=======
.. code-block:: python
   :linenos:

   import pdc
   from pdc import Object
   import numpy as np

   with pdc.ServerContext():
      pdc.init()
      #create temporary container
      cont = pdc.Container('cont', lifetime=pdc.Container.Lifetime.TRANSIENT)

      #create np data array of 128 doubles
      data = np.full(128, 1.0, dtype=np.float64)

      #Method 1: create object from array:
      obj1 = cont.object_from_array('objectexample_obj1', data)

      out_data = obj1.get_data().wait()
      for val in out_data:
         assert val == 1.0

      #Method 2: create object from properties:
      #create object property
      prop = Object.Properties(dims=128, type=pdc.Type.DOUBLE)
      #alternatively:
      prop = Object.Properties(dims=128, type=np.double)

      #property objects can be changed like so:
      prop.app_name = 'objectexample'

      #create object
      obj2 = cont.create_object('objectexample_obj2', prop)

      #set all data to data
      obj2.set_data(data).wait()

      #test data values
      out_data = obj2.get_data().wait()
      for val in out_data:
         assert val == 1.0

.. automodule:: pdc
   :noindex:
   :imported-members:
   :members: Object

Regions
=======

A region describes a piece of an object's data.
Regions can be used to restrict the area of a tranfer request.
Example:

.. code-block:: python
   :linenos:

   import pdc
   import numpy as np

   with pdc.ServerContext():
      pdc.init()
      cont = pdc.Container('region_example_cont', lifetime=pdc.Container.Lifetime.TRANSIENT)

      data = [
         [2, 7, 6],
         [9, 5, 1],
         [4, 3, 8]
      ]

      obj = cont.object_from_array('region_example_obj', data)

      data1 = obj.get_data(pdc.region[:2]).wait() # [[2, 7, 6], [9, 5, 1]]
      data2 = obj.get_data(pdc.region[0, :2]).wait() # [[2, 7]]


.. automodule:: pdc
   :noindex:
   :undoc-members:
   :members: Region

   .. property:: region
   
   	An object used to create regions.
   	See :class:`Region` for details.

.. _queries:

Queries
=======

Queries search for elements in an object.  They can also search for elements in multiple objects, in which case each object will be treated as a column of data, and matching rows are returned.

A query consists of one or more clauses where one object's data is compared, combined with AND (&) or OR (|)

For example, with 2 objects with these contents:

= =
a b
= =
1 2
3 3
5 8
7 0
= =

The query ``a.data > 3 | b.data > 4`` would return:

= =
a b
= =
5 8
7 0
= =

Queries can also be restricted to a specific region.

Here is a full program that performs the previous query:

.. code-block:: python
   :linenos:
   
   import pdc
   import numpy as np

   with pdc.ServerContext():
      pdc.init()
      cont = pdc.Container('test')
      a = cont.object_from_array('a', [1, 3, 5, 7])
      b = cont.object_from_array('b', [2, 3, 8, 0])
      
      query = (a.data > 3) | (b.data > 4)
      result = query.get_result()
      a_data = result[a] #5 7
      b_data = result[b] #8 0

.. automodule:: pdc
   :undoc-members:
   :members: Query
   :noindex:
   :exclude-members: Query

   .. autoclass:: pdc.Query
      :members:
      :undoc-members:
      :exclude-members: Result

      .. autoclass:: pdc.Query.Result
         :members:
         :undoc-members:

         .. property:: hits

            Number of hits in the result.
            If you *only* want the number of hits, use :func:`query.get_num_hits`




Transformations and Analysis
============================

These wrap PDC's in-flight transformation (PDC TF) and region analysis (PDC AN) APIs, and need a PDC build
that includes them.

A :class:`pdc.TransformGraph` routes an object's data through a graph of functions, for example compression,
on its way to storage and back, so reads return what was written.
An :class:`pdc.AnalysisGraph` derives new objects from existing ones on the server: attach the graph's input
and output states to object regions, write the inputs, and read the output like any other object.
Both are loaded from a JSON file that must be readable at the same path on the server.
See the PDC documentation for the JSON formats and the built-in functions.

.. code-block:: python
   :linenos:

   import pdc
   import numpy as np

   with pdc.ServerContext():
      pdc.init()
      cont = pdc.Container('fields')
      floats = pdc.Object.Properties(dims=(100,), type=pdc.Type.FLOAT)
      vx, vy, vz = (cont.create_object(name, floats) for name in ('vx', 'vy', 'vz'))
      mag = cont.create_object('magnitude', pdc.Object.Properties(dims=(100,), type=pdc.Type.DOUBLE))

      with pdc.AnalysisGraph('vector_magnitude.json') as graph:
         for state, obj in (('vx', vx), ('vy', vy), ('vz', vz), ('magnitude', mag)):
            graph.attach(state, obj)
         for obj in (vx, vy, vz):
            obj.set_data(np.random.rand(100).astype(np.float32)).wait()
         magnitude = mag.get_data().wait()

.. automodule:: pdc
   :noindex:
   :members: TransformGraph, AnalysisGraph

Indices and tables
==================

* :ref:`genindex`
* :ref:`modindex`
* :ref:`search`
