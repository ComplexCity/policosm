"""
Read and write street networks as adjacency matrices.

The matrix is stored with :func:`scipy.sparse.save_npz` (``.npz``) and the
node order/positions in a CSV file (``node_id, x, y``, CRS in a header
comment).  Undirected networks produce a symmetric matrix.  See
:mod:`policosm.geoNetworks.spectral` for the implementation and spectral
analyses built on the same matrices.
"""

from policosm.geoNetworks.spectral import adjacency, read_adjm, write_adjm

__all__ = ["adjacency", "read_adjm", "write_adjm"]
