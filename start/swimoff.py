import json
from dataclasses import asdict

from swimcore import Problem, dump, fields, identifier, positive_int, text


SCHEMA = '''
CREATE TABLE IF NOT EXISTS swimoff_installations (
    project TEXT PRIMARY KEY REFERENCES start_projects(project),
    card TEXT NOT NULL,
    lanes_json TEXT NOT NULL,
    original_finish_ids_json TEXT NOT NULL,
    proposal_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS swimoff_blocks (
    project TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS swimoff_runs (
    project TEXT PRIMARY KEY,
    run_id TEXT NOT NULL UNIQUE,
    request_id TEXT NOT NULL,
    card TEXT NOT NULL,
    lanes_json TEXT NOT NULL
);
'''


def normalize_swimoff_lanes(lanes):
    if not isinstance(lanes, list) or not lanes:
        raise Problem(400, 'swimoff_lanes_required')
    normalized = []
    previous = 0
    competitors = set()
    for entry in lanes:
        fields(entry, ('lane', 'competitor'))
        lane = positive_int(entry['lane'], 'lane')
        competitor = identifier(entry['competitor'], 'competitor')
        if lane <= previous or competitor in competitors:
            raise Problem(400, 'invalid_swimoff_lane', entry)
        previous = lane
        competitors.add(competitor)
        normalized.append({'lane': lane, 'competitor': competitor})
    return normalized


def normalize_finish_ids(value, size):
    if not isinstance(value, list) or len(value) != size:
        raise Problem(400, 'invalid_swimoff_finish_ids')
    return [text(item, 'finish_id') for item in value]


def installation_outcome(row):
    return {'project': row['project'], 'card': row['card'],
            'lanes': json.loads(row['lanes_json']),
            'original_finish_ids': json.loads(row['original_finish_ids_json'])}


def read_swimoff_installation(db, project):
    row = db.execute('SELECT * FROM swimoff_installations WHERE project = ?', (project,)).fetchone()
    return installation_outcome(row) if row else None


def install_swimoff_card(db, proposal):
    fields(proposal, ('project', 'card', 'lanes', 'original_finish_ids'))
    project = identifier(proposal['project'], 'project')
    card = text(proposal['card'], 'card')
    lanes = normalize_swimoff_lanes(proposal['lanes'])
    finish_ids = normalize_finish_ids(proposal['original_finish_ids'], len(lanes))
    normalized = {'project': project, 'card': card, 'lanes': lanes, 'original_finish_ids': finish_ids}
    row = db.execute('SELECT * FROM swimoff_installations WHERE project = ?', (project,)).fetchone()
    if row is not None:
        if row['proposal_json'] != dump(normalized):
            raise Problem(409, 'swimoff_installation_conflict', project)
        return installation_outcome(row)
    if db.execute('SELECT 1 FROM start_projects WHERE project = ?', (project,)).fetchone() is None:
        raise Problem(409, 'initial_installation_required')
    db.execute('INSERT INTO swimoff_installations VALUES (?, ?, ?, ?, ?)',
               (project, card, dump(lanes), dump(finish_ids), dump(normalized)))
    return {'project': project, 'card': card, 'lanes': lanes, 'original_finish_ids': finish_ids}


def swimoff_run_receipt(row):
    return {'project': row['project'], 'card': row['card'], 'request': row['request_id'],
            'run_id': row['run_id'], 'lanes': json.loads(row['lanes_json'])}


def read_swimoff_run(db, project):
    row = db.execute('SELECT * FROM swimoff_runs WHERE project = ?', (project,)).fetchone()
    return swimoff_run_receipt(row) if row else None


def block_swimoff(db, project):
    project = identifier(project, 'project')
    run = read_swimoff_run(db, project)
    if run is not None:
        return {'project': project, 'blocked': False, 'launch': run}
    db.execute('INSERT INTO swimoff_blocks(project) VALUES (?) ON CONFLICT(project) DO NOTHING',
               (project,))
    return {'project': project, 'blocked': True}


def get_swimoff_run(db, run_id):
    row = db.execute('SELECT * FROM swimoff_runs WHERE run_id = ?', (run_id,)).fetchone()
    if row is None:
        return None
    return {'run_id': row['run_id'], 'project': row['project'], 'group': 3,
            'request': row['request_id'], 'card': row['card'], 'start_order': 0,
            'lanes': json.loads(row['lanes_json'])}


def swimoff_state(db, project):
    project = identifier(project, 'project')
    return {'project': project,
            'installed': read_swimoff_installation(db, project),
            'launch': read_swimoff_run(db, project),
            'blocked': db.execute('SELECT 1 FROM swimoff_blocks WHERE project = ?',
                                  (project,)).fetchone() is not None}


def launch_swimoff(db, project, card, request):
    project = identifier(project, 'project')
    card = text(card, 'card')
    request = identifier(request, 'request')
    prior_row = db.execute('SELECT * FROM swimoff_runs WHERE project = ? AND request_id = ?',
                           (project, request)).fetchone()
    if prior_row is not None:
        if prior_row['card'] != card:
            raise Problem(409, 'swimoff_launch_request_conflict', request)
        return swimoff_run_receipt(prior_row)
    row = db.execute('SELECT * FROM swimoff_installations WHERE project = ? AND card = ?',
                     (project, card)).fetchone()
    if row is None:
        raise Problem(409, 'swimoff_card_not_installed', card)
    if db.execute('SELECT 1 FROM swimoff_blocks WHERE project = ?', (project,)).fetchone() is not None:
        raise Problem(409, 'swimoff_concession_stands', project)
    if read_swimoff_run(db, project) is not None:
        raise Problem(409, 'swimoff_already_started', project)
    run_id = f'{project}:swimoff:run'
    lanes = json.loads(row['lanes_json'])
    db.execute('INSERT INTO swimoff_runs VALUES (?, ?, ?, ?, ?)',
               (project, run_id, request, card, dump(lanes)))
    return {'project': project, 'card': card, 'request': request, 'run_id': run_id, 'lanes': lanes}
