from fleet_monitoring.models import Alert, SEVERITY_WARNING
from fleet_monitoring.lifecycle import assign_states


def _alert(site, rule, detail):
    return Alert(site, rule, SEVERITY_WARNING, "x", detail)


def test_assign_states_marks_new_ongoing_resolved():
    prev = [
        _alert("a.com", "bandwidth_spike", {"v": 1}),    # will persist -> ongoing
        _alert("b.com", "bot_ratio", {"v": 2}),          # gone this run -> resolved
    ]
    current = [
        _alert("a.com", "bandwidth_spike", {"v": 1}),    # same fp -> ongoing
        _alert("c.com", "probe_failure", {"v": 3}),      # brand new -> new
    ]
    result = assign_states(current, prev)
    by_site = {a.site_key: a for a in result}
    assert by_site["a.com"].state == "ongoing"
    assert by_site["c.com"].state == "new"
    assert by_site["b.com"].state == "resolved"           # carried in from prev
    assert by_site["b.com"] not in current                # resolved alerts appended
