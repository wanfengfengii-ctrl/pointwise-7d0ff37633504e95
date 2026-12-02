from dataclasses import dataclass
import json

from close.coverage import fetch_run_evidence
from meet.events import get_event
from swimcore import Problem, dump, positive_int, store, text


SCHEMA = '''
CREATE TABLE IF NOT EXISTS final_finishes (
    project TEXT NOT NULL REFERENCES events(project),
    run_id TEXT NOT NULL,
    lane INTEGER NOT NULL,
    competitor TEXT NOT NULL,
    state TEXT NOT NULL,
    ms INTEGER,
    finish_id TEXT NOT NULL UNIQUE,
    PRIMARY KEY (run_id, lane)
);
CREATE TABLE IF NOT EXISTS final_runs (
    project TEXT NOT NULL REFERENCES events(project),
    run_id TEXT NOT NULL UNIQUE,
    group_no INTEGER NOT NULL,
    start_order INTEGER NOT NULL,
    card TEXT NOT NULL,
    request_id TEXT NOT NULL,
    lanes_json TEXT NOT NULL,
    PRIMARY KEY (project, group_no)
);
'''


@dataclass(frozen=True)
class FinishRecord:
    project: str
    run_id: str
    lane: int
    competitor: str
    state: str
    ms: int | None
    finish_id: str


def read_run_evidence(db, run_id):
    row = db.execute('SELECT * FROM final_runs WHERE run_id = ?', (run_id,)).fetchone()
    if row is None:
        return None
    return {'project': row['project'], 'run_id': row['run_id'], 'group': row['group_no'],
            'start_order': row['start_order'], 'card': row['card'], 'request': row['request_id'],
            'lanes': json.loads(row['lanes_json'])}


def remember_run(db, run):
    project = run['project']
    db.execute(
        '''INSERT INTO final_runs(project, run_id, group_no, start_order, card, request_id, lanes_json)
           VALUES (?, ?, ?, ?, ?, ?, ?)
           ON CONFLICT(project, group_no) DO UPDATE SET run_id = excluded.run_id,
           start_order = excluded.start_order, card = excluded.card,
           request_id = excluded.request_id, lanes_json = excluded.lanes_json''',
        (project, run['run_id'], run['group'], run['start_order'], run['card'], run['request'],
         dump(run['lanes'])),
    )


def read_finish_records(db, run_id):
    rows = db.execute('SELECT * FROM final_finishes WHERE run_id = ? ORDER BY lane', (run_id,))
    return [FinishRecord(**dict(row)) for row in rows]


def record_finish(database, peer, run_id, lane, state, ms=None):
    run_id = text(run_id, 'run_id')
    lane = positive_int(lane, 'lane')
    if state == 'finished':
        ms = positive_int(ms, 'ms')
    elif state != 'dnf' or ms is not None:
        raise Problem(400, 'invalid_finish_mark')
    with store(database) as db:
        original = lookup_finish(db, run_id, lane)
        if original is not None:
            return replay_finish(original, state, ms)
        known = read_run_evidence(db, run_id)
    if known is None:
        run = fetch_run_evidence(peer, run_id)
        known = {'project': run['project'], 'run_id': run['run_id'], 'group': run['group'],
                 'start_order': run['start_order'], 'card': run['card'], 'request': run['request'],
                 'lanes': run['lanes']}
    else:
        run = known
    swimmer = next((entry['competitor'] for entry in run['lanes'] if entry['lane'] == lane), None)
    if swimmer is None:
        raise Problem(409, 'lane_not_in_run', lane)
    finish_id = f'{run_id}:finish:{lane}'
    project = run['project']
    with store(database, write=True) as db:
        original = lookup_finish(db, run_id, lane)
        if original is not None:
            return replay_finish(original, state, ms)
        get_event(db, project)
        remember_run(db, known)
        db.execute('INSERT INTO final_finishes VALUES (?, ?, ?, ?, ?, ?, ?)',
                   (project, run_id, lane, swimmer, state, ms, finish_id))
    return FinishRecord(project, run_id, lane, swimmer, state, ms, finish_id)


def lookup_finish(db, run_id, lane):
    row = db.execute('SELECT * FROM final_finishes WHERE run_id = ? AND lane = ?',
                     (run_id, lane)).fetchone()
    return FinishRecord(**dict(row)) if row else None


def replay_finish(original, state, ms):
    if (original.state, original.ms) != (state, ms):
        raise Problem(409, 'finish_mark_conflict', original.finish_id)
    return original
