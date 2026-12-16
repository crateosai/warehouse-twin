from validate import _scheduled_work


def test_rejects_booked_work_over_a_break():
    meta = {"shifts": {"people": {"receiver": {"start": 0, "end": 100, "gaps": [
        {"kind": "break", "start": 40, "end": 50},
    ]}}}}
    task = {"id": "unload-a", "operatorId": "receiver", "assignedTs": 20, "endTs": 43, "travelMs": 5, "handleMs": 10}
    assert _scheduled_work(meta, {}, [], [task]) == ["unload-a: booked work overlaps receiver's break"]
    assert _scheduled_work(meta, {}, [], [{**task, "endTs": 40}]) == []


def test_requires_one_departure_at_or_after_the_scheduled_time():
    master = {"trucks": {"outbound": {"trailerId": "trailer", "departs": 50}}}
    departure = {"type": "TRUCK_DEPART", "ts": 50, "refs": {"trailerId": "trailer"},
                 "payload": {"truckId": "outbound", "scheduledDepart": 50}}
    assert _scheduled_work({}, master, [departure], []) == []
    assert _scheduled_work({}, master, [departure, departure], []) == ["outbound: expected one scheduled departure, found 2"]
    assert _scheduled_work({}, master, [{**departure, "ts": 49}], []) == ["outbound: departure does not match its schedule or trailer"]
