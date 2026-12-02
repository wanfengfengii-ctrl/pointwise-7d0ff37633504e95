import argparse
import json
import tempfile
from contextlib import closing, contextmanager
from http.client import HTTPConnection

from swimcore import Problem, dump
from tests.support import ENTRIES, PRELIM_TIMES, MeetHarness


PROJECT = "P"
BOOK = {"project": PROJECT, "book": "Book"}
ISSUE = {"project": PROJECT, "request": "S"}
CONCEDE = {"project": PROJECT, "competitor": "A", "request": "C"}


def require(condition, detail):
    if not condition:
        raise AssertionError(detail)


def post(address, operation, expected_status, **body):
    with closing(HTTPConnection(*address, timeout=5)) as connection:
        connection.request("POST", "/" + operation, dump(body), {"Content-Type": "application/json"})
        response = connection.getresponse()
        result = json.loads(response.read())
        require(response.status == expected_status, (operation, expected_status, response.status, result))
        return result


def finish(meet, run_id, lane, ms, status=200):
    return post(meet.results_address, "finish", status, run_id=run_id, lane=lane,
                state="dnf" if ms is None else "finished", ms=ms)


@contextmanager
def ready(enabled, *, tie=True):
    with tempfile.TemporaryDirectory() as directory:
        meet = MeetHarness(directory)
        try:
            meet.open()
            options = {"swimoff": True} if enabled else {}
            meet.result("setup", project=PROJECT, capacity=2, entries=ENTRIES, **options)
            for attempt, ms in enumerate(PRELIM_TIMES, 1):
                meet.result("prelim_read", project=PROJECT, reading=f"T{attempt}", attempt=attempt,
                            state="timed", ms=ms)
            release = meet.result("publish", project=PROJECT, batch="V1")
            require(release["state"] == "confirmed", release)
            marks = ((30000, 30000 if tie else 31000), (30400, 30500))
            originals = []
            for group, pair in enumerate(marks, 1):
                card = meet.site("current_card", project=PROJECT, group=group)
                run = meet.site("launch", project=PROJECT, group=group, card=card["card"], request=f"L{group}")
                recorded = [finish(meet, run["run_id"], lane, ms) for lane, ms in enumerate(pair, 1)]
                if group == 1:
                    originals = recorded
            yield meet, originals
        finally:
            meet.close()


def close_book(meet, status=200):
    return post(meet.results_address, "close", status, **BOOK)


def verify_original(book, originals, places):
    first = next(heat for heat in book["heats"] if heat["group"] == 1)
    require([heat["group"] for heat in book["heats"]] == [1, 2], book)
    require([row["place"] for row in first["lanes"]] == places, first)
    for row, receipt in zip(first["lanes"], originals, strict=True):
        require({key: row[key] for key in receipt if key != "project"} ==
                {key: value for key, value in receipt.items() if key != "project"}, row)


def baseline():
    with ready(False) as (meet, originals):
        book = close_book(meet)
        verify_original(book, originals, [1, 1])
        require("swimoff" not in book, book)
        meet.restart()
        require(meet.result("book", **BOOK) == book, book)
        print(json.dumps(book, ensure_ascii=False))


def installed_card(meet, originals):
    pending = close_book(meet, 202)
    require(pending["missing"], pending)
    card = post(meet.results_address, "swimoff", 200, **ISSUE)
    require(card["original_finish_ids"] == [row["finish_id"] for row in originals], card)
    require(card["lanes"] == [{"lane": row["lane"], "competitor": row["competitor"]}
                              for row in originals], card)
    return {"project": PROJECT, "card": card["card"], "request": "F"}


def verify_seat(meet, originals, seat):
    book = close_book(meet)
    verify_original(book, originals, [1, 1])
    allocation = book["swimoff"]
    require(allocation["seat"] == seat, allocation)
    require(allocation["original_finish_ids"] == [row["finish_id"] for row in originals], allocation)
    meet.restart()
    require(meet.result("book", **BOOK) == close_book(meet) == book, book)
    print(json.dumps(book, ensure_ascii=False))
    return allocation


def race_case(marks, seat, *, lose_reply=False):
    with ready(True) as (meet, originals):
        launch = installed_card(meet, originals)
        if lose_reply:
            meet.stop_results()
            meet.drop_next_reply("swimoff_launch")
            try:
                meet.via_relay("swimoff_launch", **launch)
            except Problem as error:
                require((error.status, error.code) == (503, "peer_unavailable"), error)
            else:
                raise AssertionError("Expected the relay to drop the launch reply")
            meet.restart()
        run = None if lose_reply else post(meet.site_address, "swimoff_launch", 200, **launch)
        post(meet.results_address, "swimoff_concede", 409, **CONCEDE)
        replay = post(meet.site_address, "swimoff_launch", 200, **launch)
        status = post(meet.results_address, "swimoff_status", 200, project=PROJECT)
        require(status["launch"] == replay, status)
        if run is not None:
            require(replay == run, (replay, run))
        run_id = replay["run_id"]
        require(run_id not in {row["run_id"] for row in originals}, replay)
        finish(meet, originals[0]["run_id"], 1, 39000, 409)
        first = finish(meet, run_id, 1, marks[0])
        pending = close_book(meet, 202)
        require(any(isinstance(item, dict) and item.get("run_id") == run_id and item.get("lane") == 2
                    for item in pending["missing"]), pending)
        second = finish(meet, run_id, 2, marks[1])
        allocation = verify_seat(meet, originals, seat)
        require(allocation["run"] == replay and allocation["finishes"] == [first, second]
                and allocation["concession"] is None, allocation)
        require(post(meet.site_address, "swimoff_launch", 200, **launch) == replay, replay)


def concession_case(*, installed):
    with ready(True) as (meet, originals):
        launch = installed_card(meet, originals) if installed else None
        meet.site_jobs.close()
        if installed:
            pending = post(meet.results_address, "swimoff_concede", 202, **CONCEDE)
            require(pending["state"] == "pending", pending)
            meet.restart()
        concession = post(meet.results_address, "swimoff_concede", 200, **CONCEDE)
        meet.restart()
        if launch is not None:
            post(meet.site_address, "swimoff_launch", 409, **launch)
        else:
            post(meet.results_address, "swimoff", 409, **ISSUE)
        allocation = verify_seat(meet, originals, "B")
        require(allocation["concession"] == concession and allocation["run"] is None
                and allocation["finishes"] == [], allocation)
        require(post(meet.results_address, "swimoff_concede", 200, **CONCEDE) == concession, concession)
        post(meet.results_address, "swimoff_concede", 409, **{**CONCEDE, "competitor": "B"})


def feature():
    race_case((30100, 30200), "A", lose_reply=True)
    concession_case(installed=True)
    concession_case(installed=False)
    race_case((30100, 30100), None)
    race_case((None, None), None)
    race_case((None, 30200), "B")
    with ready(True, tie=False) as (meet, originals):
        book = close_book(meet)
        verify_original(book, originals, [1, 2])
        require("swimoff" not in book, book)


def main():
    parser = argparse.ArgumentParser(description="Replay the meet against two local services")
    parser.add_argument("mode", choices=("baseline", "feature"))
    args = parser.parse_args()
    if args.mode == "baseline":
        baseline()
    else:
        feature()


if __name__ == "__main__":
    main()
