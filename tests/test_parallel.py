"""Simulations at the same time (contour/optimize.py).

PX1  The result is the same with any number of workers: every output file of a design is byte for
     byte what the serial search writes, on the same machine and interpreter.
PX2  One worker unless CONTOUR_SIM_WORKERS says otherwise, capped; a value that is not a number
     means one. The design service shares the processors between layouts and simulations.
PX3  With one worker no process pool is created, so the serial path is the code that ran before.
PX4  An error inside a simulation reaches the caller with any number of workers.
"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from contour import optimize
from contour.designer import design
from tests import designer_golden as dg


def run_design(workers, **site):
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / 'out'
        with mock.patch.dict(os.environ, {'CONTOUR_SIM_WORKERS': str(workers)}):
            design(dg.write_site(td, **site), out, log=lambda *a: None)
        return {p.name: p.read_bytes() for p in sorted(out.iterdir()) if p.is_file()}


class ParallelSimulations(unittest.TestCase):
    def test_PX1_outputs_are_identical_with_one_worker_and_with_several(self):
        for site in ({}, {'layout_override': {'mode': 'perimeter_hedge', 'hedge_width_m': 10}}):
            serial = run_design(1, **site)
            for workers in (2, 3):
                parallel = run_design(workers, **site)
                self.assertEqual(sorted(serial), sorted(parallel))
                changed = [name for name in serial if serial[name] != parallel[name]]
                self.assertEqual(changed, [], f'{workers} workers, {site or "search"}')
            self.assertIn('OUTPUT_SHA256.json', serial)

    def test_PX2_one_worker_unless_told_and_never_more_than_the_cap(self):
        self.assertEqual(optimize.sim_workers({}), 1)
        self.assertEqual(optimize.sim_workers({'CONTOUR_SIM_WORKERS': '4'}), 4)
        self.assertEqual(optimize.sim_workers({'CONTOUR_SIM_WORKERS': '0'}), 1)
        self.assertEqual(optimize.sim_workers({'CONTOUR_SIM_WORKERS': '-3'}), 1)
        self.assertEqual(optimize.sim_workers({'CONTOUR_SIM_WORKERS': 'many'}), 1)
        self.assertEqual(optimize.sim_workers({'CONTOUR_SIM_WORKERS': '999'}), optimize.MAX_SIM_WORKERS)

    def test_PX2_the_service_shares_processors_between_layouts_and_simulations(self):
        from contour import service
        seen = {}

        def fake_run(cmd, env=None, **kw):
            seen['workers'] = env['CONTOUR_SIM_WORKERS']
            return mock.Mock(stderr='boom', returncode=1)
        with tempfile.TemporaryDirectory() as td, mock.patch('os.cpu_count', return_value=8), \
                mock.patch.dict(os.environ, {}, clear=False), mock.patch('subprocess.run', fake_run):
            os.environ.pop('CONTOUR_SIM_WORKERS', None)
            svc = service.Service(Path(td), jobs=2)
            svc._run_process(Path(td))
            self.assertEqual(seen['workers'], '4')
            with mock.patch.dict(os.environ, {'CONTOUR_SIM_WORKERS': '3'}):
                svc._run_process(Path(td))
            self.assertEqual(seen['workers'], '3', 'an operator setting is kept')

    def test_PX3_one_worker_creates_no_process_pool(self):
        with mock.patch.object(optimize, 'ProcessPoolExecutor', side_effect=AssertionError('no pool with one worker')):
            self.assertTrue(run_design(1))

    def test_PX4_an_error_in_a_simulation_reaches_the_caller(self):
        import multiprocessing
        # a patched kernel reaches worker processes only where they are forked from this one
        for workers in (1, 2) if multiprocessing.get_start_method() == 'fork' else (1,):
            with mock.patch.object(optimize, 'simulate', side_effect=RuntimeError('kernel failed')):
                with self.assertRaisesRegex(RuntimeError, 'kernel failed'):
                    run_design(workers)


if __name__ == '__main__':
    unittest.main()
