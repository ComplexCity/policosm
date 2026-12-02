"""Network input/output."""

from .adjacency_matrix import read_adjm, write_adjm
from .io import read_network, write_network

__all__ = ["read_adjm", "write_adjm", "read_network", "write_network"]
