"""End to end in the master role: a real interface -> the real GeventProtocolProxyManager -> a real DNP3 proxy
process -> dnp3py's own outstation in dnp3_outstation_sim.py.

Needs only the installed packages and a free local port; no hardware. Skipped if dnp3py is not installed. The tests
share one outstation and one proxy for the module; every test that writes reverts on the way out.
"""
import pytest

pytest.importorskip('dnp3.outstation')

from protocol_proxy.manager.gevent import GeventProtocolProxyManager
from volttrontesting.waiting import free_port

from volttron.driver.base.config import RemoteConfig
from volttron.driver.interfaces.dnp3.config import Dnp3PointConfig
from volttron.driver.interfaces.dnp3.dnp3 import Dnp3

from tests.e2e_support import Agent, start_outstation, stop

DEVICE = 'campus/b/der'
T = f'{DEVICE}/{{}}'.format

ROWS = [dict(volttron_point_name='AI_2', object_group=30, variation=6, index=2, scaling=0.1, units='Volts'),
        dict(volttron_point_name='AI_3', object_group=30, variation=6, index=3, units='W'),
        dict(volttron_point_name='AI_9', object_group=30, variation=6, index=9),                        # not on the outstation
        dict(volttron_point_name='BI_0', object_group=1, variation=2, index=0),
        dict(volttron_point_name='BI_1', object_group=1, variation=2, index=1),
        dict(volttron_point_name='BO_0', object_group=10, variation=2, index=0, writable=True),
        dict(volttron_point_name='BO_1', object_group=10, variation=2, index=1, writable=True, control_mode='sbo'),
        dict(volttron_point_name='AO_0', object_group=40, variation=1, index=0, writable=True, scaling=10, default_value='100'),
        dict(volttron_point_name='AO_1', object_group=40, variation=1, index=1, writable=True, control_mode='sbo'),
        dict(volttron_point_name='CTR_5000', object_group=20, variation=1, index=5000)]


@pytest.fixture(scope='module', autouse=True)
def fresh_proxy_managers():
    GeventProtocolProxyManager.reset()
    yield
    GeventProtocolProxyManager.reset()


@pytest.fixture(scope='module')
def port():
    process = start_outstation(port := free_port())
    yield port
    stop(process)


@pytest.fixture(scope='module')
def der(port):
    Dnp3.default_config = {}
    iface = Dnp3(RemoteConfig(driver_type='dnp3', outstation_ip='127.0.0.1', port=port, master_id=2, outstation_id=1,
                              response_timeout=5, integrity_poll_interval=0), driver_agent=Agent())
    for row in ROWS:
        iface.insert_register(iface.create_register(Dnp3PointConfig(**row)), DEVICE)
    iface.finalize_setup(initial_setup=True)
    return iface


@pytest.fixture(scope='module')
def poll(der):
    return der.get_multiple_points(list(der.point_map))


@pytest.fixture
def reverted(der):
    """The interface, reverted after the test. Reading first records the clean values revert_all restores."""
    der.get_multiple_points(list(der.point_map))
    yield der
    der.revert_all()


def test_proxy_launched_and_outstation_registered(der):
    assert der.proxy_peer is not None and der.proxy_peer.socket_params is not None


def test_poll_scales_analog_inputs(poll):
    results, _ = poll
    assert results[T('AI_2')] == pytest.approx(240.1, abs=1e-6) and results[T('AI_3')] == 50000.0


def test_poll_reads_binary_inputs_outputs_and_a_counter(poll):
    results, _ = poll
    assert results[T('BI_0')] is True and results[T('BI_1')] is False and results[T('BO_0')] is False
    assert results[T('CTR_5000')] == 42


def test_poll_scales_analog_output_status(poll):
    results, _ = poll
    assert results[T('AO_0')] == 100.0 and results[T('AO_1')] == 20.0


def test_poll_isolates_an_unknown_index_to_its_point(poll):
    assert list(poll[1]) == [T('AI_9')]


def test_get_point_by_range_read(der):
    assert der.get_point(T('AI_3')) == 50000.0


def test_set_point_direct_and_scaled(reverted):
    assert reverted.set_point(T('AO_0'), '250') == 250.0            # returns the requested value
    assert reverted.get_point(T('AO_0')) == 250.0                   # visible on the outstation


def test_set_multiple_points_mixes_direct_and_sbo(reverted):
    assert reverted.set_multiple_points([(T('AO_1'), 33), (T('BO_0'), True), (T('BO_1'), 'on')]) \
        == ({T('AO_1'): 33.0, T('BO_0'): True, T('BO_1'): True}, {})
    results, _ = reverted.get_multiple_points([T('AO_1'), T('BO_0'), T('BO_1')])
    assert results == {T('AO_1'): 33.0, T('BO_0'): True, T('BO_1'): True}       # visible on the outstation


def test_refused_control_reports_the_echoed_status(der):
    assert der.set_multiple_points([(T('AO_1'), 5000)]) == ({}, {T('AO_1'): 'status OUT_OF_RANGE'})


def test_write_to_a_read_only_point_is_rejected(der):
    with pytest.raises(Exception, match='read only'):
        der.set_point(T('AI_2'), 1)


def test_revert_all_restores_default_and_clean_values(reverted):
    reverted.set_multiple_points([(T('AO_0'), 250), (T('AO_1'), 33), (T('BO_0'), True)])
    reverted.revert_all()
    results, _ = reverted.get_multiple_points([T('AO_0'), T('AO_1'), T('BO_0')])
    assert results == {T('AO_0'): 100.0, T('AO_1'): 20.0, T('BO_0'): False}
