"""End to end in the outstation role: one real proxy process serves an outstation for an interface in the outstation
role, and a second interface in the master role reaches it through the same proxy, with a proxy crash near the end.

The tests share the proxy for the module and run in this file's order.
"""
import pytest

pytest.importorskip('dnp3.outstation')

from protocol_proxy.manager.gevent import GeventProtocolProxyManager
from volttrontesting.waiting import free_port, wait_for

from volttron.driver.base.config import RemoteConfig
from volttron.driver.interfaces.dnp3.config import Dnp3PointConfig
from volttron.driver.interfaces.dnp3.dnp3 import Dnp3

from tests.e2e_support import Agent, AgentTree

S = 'campus/b/served/{}'.format          # the served outstation's topics
M = 'campus/b/master/{}'.format          # the master's view of the same points

ROWS = [dict(volttron_point_name='AI_2', object_group=30, variation=6, index=2, scaling=0.1, units='Volts', default_value='240.1'),
        dict(volttron_point_name='AI_3', object_group=30, variation=6, index=3),                                   # no starting value
        dict(volttron_point_name='BI_0', object_group=1, variation=2, index=0, default_value='TRUE', event_class=1),
        dict(volttron_point_name='BO_0', object_group=10, variation=2, index=0, default_value='FALSE'),           # remote-writable
        dict(volttron_point_name='AO_0', object_group=40, variation=1, index=0, scaling=10, default_value='100'),  # remote-writable
        dict(volttron_point_name='AO_1', object_group=40, variation=1, index=1, remote_writable=False, default_value='7'),
        dict(volttron_point_name='CTR_5', object_group=20, variation=1, index=5, default_value='42')]


def master_row(row: dict) -> dict:
    """The master's row for a served row: no served-only settings, outputs writable."""
    row = {k: v for k, v in row.items() if k not in ('default_value', 'event_class', 'remote_writable')}
    row['writable'] = row['object_group'] in (10, 40)
    return row


@pytest.fixture(scope='module', autouse=True)
def fresh_proxy_managers():
    GeventProtocolProxyManager.reset()
    yield
    GeventProtocolProxyManager.reset()


@pytest.fixture(scope='module')
def port():
    return free_port()


@pytest.fixture(scope='module')
def served(port):
    Dnp3.default_config = {}
    iface = Dnp3(RemoteConfig(driver_type='dnp3', driver_role='outstation', bind_host='127.0.0.1', port=port,
                              master_id=2, outstation_id=1), driver_agent=Agent())
    for row in iface.prepare_registry_config([dict(r) for r in ROWS], iface.config):
        iface.insert_register(iface.create_register(Dnp3PointConfig(**row)), 'campus/b/served')
    iface.finalize_setup(initial_setup=True)
    return iface


@pytest.fixture(scope='module')
def master(served, port):
    iface = Dnp3(RemoteConfig(driver_type='dnp3', outstation_ip='127.0.0.1', port=port, master_id=2, outstation_id=1,
                              response_timeout=5, integrity_poll_interval=0), driver_agent=Agent())
    for row in ROWS:
        iface.insert_register(iface.create_register(Dnp3PointConfig(**master_row(row))), 'campus/b/master')
    iface.finalize_setup(initial_setup=True)
    return iface


def test_served_rows_default_to_data_source_server_and_writable(served):
    rows = served.prepare_registry_config([dict(r) for r in ROWS], served.config)
    assert all(r['data_source'] == 'server' and r['writable'] is True for r in rows)


def test_outstation_served_and_its_table_pushed_on_registration(served):
    assert served.proxy_peer is not None and served.proxy_peer.socket_params is not None
    assert wait_for(lambda: S('CTR_5') in served.driver_agent.flat())
    pushed = served.driver_agent.flat()
    assert pushed[S('AI_2')] == pytest.approx(240.1, abs=1e-6) and pushed[S('AO_0')] == 100.0
    assert S('AI_3') not in pushed


def test_master_registers_with_the_same_proxy(served, master):
    assert master.proxy_peer is not None and master.proxy_peer is served.proxy_peer


def test_master_reads_the_starting_values(master):
    results, errors = master.get_multiple_points(list(master.point_map))
    assert results[M('AI_2')] == pytest.approx(240.1, abs=1e-6) and results[M('BI_0')] is True
    assert results[M('AO_0')] == 100.0 and results[M('CTR_5')] == 42 and results[M('BO_0')] is False
    assert 'offline' in errors[M('AI_3')]                   # a served point never set is offline for the master


def test_platform_writes_served_values(served, master):
    served.driver_agent.pushed.clear()
    written = {S('AI_2'): 230.5, S('AI_3'): 12.0, S('BI_0'): False}
    assert served.set_multiple_points([(S('AI_2'), 230.5), (S('AI_3'), 12), (S('BI_0'), False)]) == (written, {})
    assert served.driver_agent.flat() == written                          # reflected at once
    results, _ = master.get_multiple_points([M('AI_2'), M('AI_3'), M('BI_0')])           # the master sees it
    assert results[M('AI_2')] == pytest.approx(230.5, abs=1e-6) and results[M('AI_3')] == 12.0 and results[M('BI_0')] is False
    assert served.get_multiple_points([S('AI_2'), S('AI_3')])[0] == {S('AI_2'): 230.5, S('AI_3'): 12.0}   # what the proxy holds


def test_master_operates_remote_writable_points(served, master):
    served.driver_agent.pushed.clear()
    assert master.set_multiple_points([(M('BO_0'), True), (M('AO_0'), 250)]) == ({M('BO_0'): True, M('AO_0'): 250.0}, {})
    expected = {S('BO_0'): True, S('AO_0'): 250.0}
    assert wait_for(lambda: served.driver_agent.flat() == expected), served.driver_agent.flat()    # pushed to the served side
    assert served.get_multiple_points(list(expected))[0] == expected       # the served values hold the master write


def test_control_on_a_point_that_is_not_remote_writable_is_blocked(master):
    assert master.set_multiple_points([(M('AO_1'), 1)]) == ({}, {M('AO_1'): 'status BLOCKED'})


def test_served_values_survive_a_proxy_crash_from_the_platform_memory(served, master):
    """The manager notices, both interfaces set up again, and the served values come back from the tree values sent
    with the re-registration rather than from the starting values."""
    agent = served.driver_agent
    agent.pushed.clear()
    agent.pushed.append({S('AI_2'): 230.5, S('AI_3'): 12.0, S('BI_0'): False, S('BO_0'): True, S('AO_0'): 250.0})
    agent.equipment_model = AgentTree(agent)
    try:
        old_peer = served.proxy_peer
        old_peer.process.terminate()
        assert wait_for(lambda: served.proxy_peer is not None and served.proxy_peer is not old_peer
                        and served.proxy_peer.socket_params is not None and master.proxy_peer is served.proxy_peer, 20)
        # The served outstation is up once the proxy has pushed its table again (after the entry appended above).
        assert wait_for(lambda: len(agent.pushed) > 1, 20)
        wait_for(lambda: master.get_multiple_points([M('AI_2')])[0], 20)
        results, errors = master.get_multiple_points([M('AI_2'), M('AI_3'), M('BO_0'), M('AO_0'), M('AO_1')])
        assert results[M('AI_2')] == pytest.approx(230.5, abs=1e-6), errors
        assert (results[M('AI_3')], results[M('AO_0')], results[M('AO_1')]) == (12.0, 250.0, 7.0) and results[M('BO_0')] is True
    finally:
        agent.equipment_model = None


def test_revert_all_restores_the_starting_values(served, master):
    served.set_multiple_points([(S('AI_2'), 230.5), (S('AO_0'), 250), (S('BO_0'), True)])
    served.driver_agent.pushed.clear()
    served.revert_all()
    results, _ = master.get_multiple_points([M('AI_2'), M('AO_0'), M('BO_0')])
    assert results[M('AI_2')] == pytest.approx(240.1, abs=1e-6) and results[M('AO_0')] == 100.0 and results[M('BO_0')] is False
