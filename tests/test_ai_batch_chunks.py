from raisonne.ai.batch import chunks


def test_chunks_split_by_size_and_keep_order():
    reqs = [({"custom_id": str(i)}, 40) for i in range(5)]
    groups = chunks(reqs, limit=100)
    assert [[r["custom_id"] for r in g] for g in groups] == [["0", "1"], ["2", "3"], ["4"]]


def test_chunks_oversized_request_gets_its_own_group():
    groups = chunks([({"custom_id": "a"}, 500), ({"custom_id": "b"}, 10)], limit=100)
    assert [len(g) for g in groups] == [1, 1]


def test_collect_all_picks_only_ended_uncollected_batches():
    from raisonne.ai import batch
    entries = [{"id": "a", "status": "ended"}, {"id": "b", "status": "collected"},
               {"id": "c", "status": "failed"}, {"id": "d", "status": "in_progress"}, {"id": "e", "status": "ended"}]
    assert batch.pending_ids(entries) == ["a", "e"]
