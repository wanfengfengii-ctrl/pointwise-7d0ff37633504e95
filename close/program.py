from dataclasses import asdict
import json

from close.coverage import check_finish_coverage, fetch_project_runs
from close.finishes import read_finish_records, remember_run
from close.receipts import get_frozen_book, save_frozen_book
from close.standings import rank_final_heat
from close.swimoff import (
    card_row, concession_receipt, concession_row, original_slots, settle_seat,
)
from meet.events import get_event
from swimcore import Problem, identifier, request_json, store


def build_meet_book(db, event, book, runs):
    for run in runs:
        remember_run(db, run)
    finishes = {run['run_id']: read_finish_records(db, run['run_id']) for run in runs}
    check_finish_coverage(event.rules, runs, finishes)
    heats = []
    for run in sorted(runs, key=lambda item: item['start_order']):
        standings = rank_final_heat(finishes[run['run_id']])
        heats.append({'group': run['group'], 'start_order': run['start_order'], 'run_id': run['run_id'],
                      'card': run['card'], 'request': run['request'],
                      'lanes': [asdict(standing) for standing in standings]})
    return {'project': event.project, 'book': book, 'heats': heats}


def site_swimoff(db, peer, project):
    """Installed card and launch receipt as the site holds them, or None if unreachable."""
    try:
        state = request_json(peer, 'swimoff_state', {'project': project})
    except Problem as error:
        if error.status == 503 and error.code == 'peer_unavailable':
            return None
        raise
    return {'installed': state.get('installed') is not None, 'launch': state.get('launch'),
            'card': card_row(db, project)}


def swimoff_missing(db, project, site):
    """Items still owed before the seat can be settled, or None when settled."""
    card = site['card']
    concession = concession_row(db, project)
    if concession is not None:
        # A concession settles the seat by itself, even when no card was installed.
        return None if concession['state'] == 'confirmed' else \
            [{'swimoff': project, 'state': 'concession_pending'}]
    if card is None:
        return [{'swimoff': project, 'state': 'card_required'}]
    if not site['installed']:
        return [{'swimoff': project, 'state': 'installation_pending'}]
    launch = site['launch']
    if launch is None:
        return [{'swimoff': project, 'state': 'not_started'}]
    records = read_finish_records(db, launch['run_id'])
    lanes = {entry['lane'] for entry in launch['lanes']}
    missing = [{'run_id': launch['run_id'], 'lane': lane}
               for lane in sorted(lanes - {record.lane for record in records})]
    return missing or None


def swimoff_record(db, project, site):
    card = site['card']
    if card is not None:
        original_finish_ids = json.loads(card['original_finish_ids_json'])
    else:
        original_finish_ids = original_slots(db, project)['original_finish_ids']
    concession = concession_row(db, project)
    if concession is not None:
        return {'seat': concession['seat'], 'original_finish_ids': original_finish_ids,
                'concession': concession_receipt(concession), 'run': None, 'finishes': []}
    launch = site['launch']
    records = read_finish_records(db, launch['run_id'])
    return {'seat': settle_seat(records), 'original_finish_ids': original_finish_ids,
            'concession': None, 'run': launch, 'finishes': [asdict(record) for record in records]}


def close_event(database, peer, project, book):
    book = identifier(book, 'book')
    with store(database) as db:
        original = get_frozen_book(db, project, book)
        if original is not None:
            return original
        event = get_event(db, project)
    runs = fetch_project_runs(peer, project)
    with store(database, write=True) as db:
        original = get_frozen_book(db, project, book)
        if original is not None:
            return original
        snapshot = build_meet_book(db, event, book, runs)
        if event.swimoff and original_slots(db, project) is not None:
            site = site_swimoff(db, peer, project)
            if site is None:
                raise Problem(503, 'peer_unavailable')
            missing = swimoff_missing(db, project, site)
            if missing is not None:
                # The two ordinary heats are already complete; only the seat is owed.
                return {'project': project, 'book': book, 'state': 'pending', 'missing': missing}
            snapshot['swimoff'] = swimoff_record(db, project, site)
        return save_frozen_book(db, project, book, snapshot)
