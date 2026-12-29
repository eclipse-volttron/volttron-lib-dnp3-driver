"""Stand-ins for the parts of the Platform Driver an interface talks to in the end-to-end tests, and the outstation
process. The interfaces under test are real and so are the proxy manager and the proxy processes they launch."""
import subprocess
import sys

from pathlib import Path

import gevent
import pytest

from volttrontesting.waiting import port_open, wait_for

OUTSTATION = Path(__file__).with_name('dnp3_outstation_sim.py')


class Core:
    spawn = staticmethod(gevent.spawn)


class Agent:
    """The driver agent of one interface: records what the interface pushes (served values, master controls)."""
    core = Core()
    equipment_model = None

    def __init__(self):
        self.pushed = []

    def publish_push(self, result):
        self.pushed.append(dict(result))

    def flat(self) -> dict:
        out = {}
        for values in self.pushed:
            out.update(values)
        return out


class AgentTree:
    """The equipment tree's memory of a served interface's values, as the values its agent was last pushed: what a
    re-registration after a proxy crash sends."""
    def __init__(self, agent: Agent):
        self.agent = agent

    def get_node(self, topic):
        flat = self.agent.flat()
        if topic not in flat:
            return None
        return type('Node', (), {'last_value': flat[topic], 'last_updated': True})()


def start_outstation(port: int) -> subprocess.Popen:
    """The dnp3py outstation in dnp3_outstation_sim.py on 127.0.0.1:port, once it accepts connections."""
    process = subprocess.Popen([sys.executable, str(OUTSTATION), str(port)])
    if not wait_for(lambda: port_open('127.0.0.1', port, timeout=0.2), timeout=10):
        stop(process)
        pytest.fail(f'the DNP3 outstation did not start on port {port}')
    return process


def stop(process: subprocess.Popen):
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
