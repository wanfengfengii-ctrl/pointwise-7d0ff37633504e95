import json

from close.finishes import read_finish_records
from meet.events import get_event
from swimcore import Problem, dump, identifier, request_json, store


SCHEMA = '''
CREATE TABLE IF NOT EXISTS swimoff_cards (
    project TEXT PRIMARY KEY REFERENCES events(project),
    request TEXT NOT NULL,
    card TEXT NOT NULL,
    lanes_json TEXT NOT NULL,
    original_finish_ids_json TEXT NOT NULL,
    proposal_json TEXT NOT NULL,
    installed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS swimoff_concessions (
    project TEXT PRIMARY KEY REFERENCES events(project),
    competitor TEXT NOT NULL,
    request TEXT NOT NULL,
    seat TEXT NOT NULL,
    state TEXT NOT NULL
);
'''


def card_row(db, project):
    return db.execute('SELECT * FROM swimoff_cards WHERE project = ?', (project,)).fetchone()


def concession_row(db, project):
    return db.execute('SELECT * FROM swimoff_concessions WHERE project = ?', (project,)).fetchone()


def book_exists(db, project):
    return db.execute('SELECT 1 FROM meet_books WHERE project = ? LIMIT 1', (project,)).fetchone() is not None


def concession_receipt(row):
    return {'project': row['project'], 'competitor': row['competitor'],
            'request': row['request'], 'seat': row['seat']}


def settle_seat(records):
    completed = [record for record in records if record.state == 'finished']
    if not completed:
        return None
    fastest = min(record.ms for record in completed)
    leaders = [record for record in completed if record.ms == fastest]
    return leaders[0].competitor if len(leaders) == 1 else None


def original_slots(db, project):
    """Two original finalists in lane order, or None when the event has no race to settle."""
    run = db.execute(
        "SELECT run_id, lanes_json FROM final_runs WHERE project = ? AND group_no = 1", (project,),
    ).fetchone()
    if run is None:
        return None
    lanes = json.loads(run['lanes_json'])
    recorded = {record.lane: record for record in read_finish_records(db, run['run_id'])}
    if any(lane['lane'] not in recorded for lane in lanes):
        return None
    completed = [record for record in recorded.values() if record.state == 'finished']
    if not completed:
        return None
    best = min(record.ms for record in completed)
    tied = sorted((record for record in completed if record.ms == best), key=lambda record: record.lane)
    if len(tied) != 2:
        return None
    return {'lanes': [{'lane': record.lane, 'competitor': record.competitor} for record in tied],
            'original_finish_ids': [record.finish_id for record in tied]}


def require_enabled(db, project):
    event = get_event(db, project)
    if not event.swimoff:
        raise Problem(409, 'swimoff_not_enabled', project)
    return event


def card_payload(row, *, installed=True):
    return {'project': row['project'], 'request': row['request'], 'card': row['card'],
            'lanes': json.loads(row['lanes_json']),
            'original_finish_ids': json.loads(row['original_finish_ids_json']),
            'state': 'installed' if installed and row['installed'] else 'pending'}


def obtain_swimoff_installation(peer, proposal):
    try:
        return request_json(peer, 'install_swimoff', proposal)
    except Problem as error:
        if error.status != 409 or error.code != 'swimoff_installation_conflict':
            if error.status == 503 and error.code == 'peer_unavailable':
                return None
            raise
    try:
        installed = request_json(peer, 'swimoff_state', {'project': proposal['project']}).get('installed')
    except Problem as error:
        if error.status == 503 and error.code == 'peer_unavailable':
            return None
        raise
    if installed is None:
        raise Problem(409, 'swimoff_installation_conflict', proposal['project'])
    expected = {key: proposal[key] for key in ('project', 'card', 'lanes', 'original_finish_ids')}
    if {key: installed.get(key) for key in expected} != expected:
        raise Problem(409, 'swimoff_installation_conflict', proposal['project'])
    return installed


def request_swimoff(database, peer, project, request):
    project = identifier(project, 'project')
    request = identifier(request, 'request')
    installed = False
    with store(database, write=True) as db:
        require_enabled(db, project)
        row = card_row(db, project)
        if row is not None:
            if row['request'] != request:
                raise Problem(409, 'swimoff_request_conflict', request)
            if row['installed']:
                return card_payload(row)
        if book_exists(db, project):
            raise Problem(409, 'event_already_closed', project)
        if row is not None:
            if concession_row(db, project) is not None:
                raise Problem(409, 'swimoff_concession_stands', project)
            proposal = json.loads(row['proposal_json'])
        else:
            if concession_row(db, project) is not None:
                raise Problem(409, 'swimoff_concession_stands', project)
            slots = original_slots(db, project)
            if slots is None:
                raise Problem(409, 'swimoff_not_triggered', project)
            card = f'{project}:swimoff'
            proposal = {'project': project, 'card': card, 'lanes': slots['lanes'],
                        'original_finish_ids': slots['original_finish_ids']}
            db.execute('INSERT INTO swimoff_cards VALUES (?, ?, ?, ?, ?, ?, 0)',
                       (project, request, card, dump(proposal['lanes']),
                        dump(proposal['original_finish_ids']), dump(proposal)))
    outcome = obtain_swimoff_installation(peer, proposal)
    with store(database, write=True) as db:
        if outcome is not None and not card_row(db, project)['installed']:
            db.execute('UPDATE swimoff_cards SET installed = 1 WHERE project = ?', (project,))
        row = card_row(db, project)
    return card_payload(row, installed=outcome is not None)


def apply_concession(database, project, competitor, request, seat):
    with store(database, write=True) as db:
        row = concession_row(db, project)
        if row is not None and (row['competitor'], row['request']) != (competitor, request):
            raise Problem(409, 'swimoff_request_conflict', request)
        db.execute('INSERT INTO swimoff_concessions VALUES (?, ?, ?, ?, ?) '
                   'ON CONFLICT(project) DO UPDATE SET state = excluded.state',
                   (project, competitor, request, seat, 'confirmed'))
        return concession_receipt(concession_row(db, project))


def request_concession(database, peer, project, competitor, request):
    project = identifier(project, 'project')
    competitor = identifier(competitor, 'competitor')
    request = identifier(request, 'request')
    with store(database, write=True) as db:
        require_enabled(db, project)
        slots = original_slots(db, project)
        if slots is None:
            raise Problem(409, 'swimoff_not_triggered', project)
        names = {slot['competitor'] for slot in slots['lanes']}
        if competitor not in names:
            raise Problem(409, 'swimoff_ineligible_conceder', competitor)
        seat = next(slot['competitor'] for slot in slots['lanes'] if slot['competitor'] != competitor)
        row = concession_row(db, project)
        if row is not None:
            if (row['competitor'], row['request']) != (competitor, request):
                raise Problem(409, 'swimoff_request_conflict', request)
            if row['state'] == 'confirmed':
                return concession_receipt(row)
        if book_exists(db, project):
            raise Problem(409, 'event_already_closed', project)
        card = card_row(db, project)
    try:
        state = request_json(peer, 'swimoff_block', {'project': project})
    except Problem as error:
        if error.status != 503 or error.code != 'peer_unavailable':
            raise
        # The site never received a launch authorization; the seat can turn over now.
        if card is None:
            return apply_concession(database, project, competitor, request, seat)
        return {**concession_receipt({'project': project, 'competitor': competitor,
                                      'request': request, 'seat': seat}), 'state': 'pending'}
    if state.get('launch') is not None:
        raise Problem(409, 'swimoff_launch_stands', state['launch']['run_id'])
    return apply_concession(database, project, competitor, request, seat)


def get_swimoff_status(db, peer, project):
    project = identifier(project, 'project')
    require_enabled(db, project)
    card = card_row(db, project)
    concession = concession_row(db, project)
    state = {'project': project,
             'card': card['card'] if card is not None else None,
             'installation': None,
             'concession': None,
             'launch': None}
    if card is not None:
        state['installation'] = 'installed' if card['installed'] else 'pending'
    if concession is not None and concession['state'] == 'confirmed':
        state['concession'] = concession_receipt(concession)
    try:
        site = request_json(peer, 'swimoff_state', {'project': project})
    except Problem as error:
        if error.status != 503 or error.code != 'peer_unavailable':
            raise
        return state
    if site.get('installed') is not None:
        state['installation'] = 'installed'
    state['launch'] = site.get('launch')
    return state
