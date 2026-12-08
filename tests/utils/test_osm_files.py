import osmium
import pytest

from policosm.utils.osm_files import apply_with_areas, sorted_copy

NODES = {3: (2.0, 48.0), 1: (2.001, 48.0), 2: (2.001, 48.001), 4: (2.0, 48.001)}


class Counter(osmium.SimpleHandler):
    def __init__(self):
        super().__init__()
        self.ids, self.areas = [], 0

    def node(self, n):
        self.ids.append(n.id)

    def area(self, a):
        self.areas += 1

    def reset(self):
        self.ids, self.areas = [], 0


@pytest.fixture
def unsorted_file(write_osm):
    return write_osm('unsorted.osm', nodes=NODES, ways=[(20, [3, 1, 2, 4, 3], {'building': 'yes'}),
                                                        (10, [1, 2], {'highway': 'residential'})])


def test_sorted_copy(tmp_path, unsorted_file):
    out = sorted_copy(unsorted_file, tmp_path / 'sorted.osm')
    handler = Counter()
    handler.apply_file(str(out))
    assert handler.ids == [1, 2, 3, 4]
    # overwrite existing destination
    assert sorted_copy(unsorted_file, out) == out


def test_apply_with_areas_retries_on_unsorted(unsorted_file):
    handler = Counter()
    apply_with_areas(handler, unsorted_file, reset=handler.reset)
    assert handler.areas == 1
    assert handler.ids == [1, 2, 3, 4]  # state was reset before the retry


def test_apply_with_areas_sorted_input(write_osm):
    path = write_osm('sorted.osm', nodes=dict(sorted(NODES.items())), ways=[(20, [3, 1, 2, 4, 3], {'building': 'yes'})])
    handler = Counter()
    apply_with_areas(handler, path)
    assert handler.areas == 1


def test_apply_with_areas_propagates_other_errors(tmp_path):
    with pytest.raises(RuntimeError):
        apply_with_areas(Counter(), tmp_path / 'missing.osm')
