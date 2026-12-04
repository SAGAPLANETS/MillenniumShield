"""Static AST and safety-gate isolation tests for countertrend research modules."""

import ast
from pathlib import Path
import unittest

from development.assembly import architecture


REPO = Path(__file__).resolve().parents[2]
RUNTIME_AND_FORMAL_FILES = (
    'RUN.cmd',
    'development/assembly/integrated_rest_run.py',
    'development/assembly/pipeline.py',
    'development/assembly/rest_analysis_feed.py',
    'development/assembly/verified_rest_view.py',
    'development/collectors/rest_trial.py',
    'development/collectors/rest_live_permit.py',
    'development/step06/router.py',
    'development/step10/rest_alert_monitor.py',
)


class CountertrendIsolationTests(unittest.TestCase):
    def test_formal_and_runtime_paths_never_import_countertrend(self):
        for rel in RUNTIME_AND_FORMAL_FILES:
            path = REPO / rel
            text = path.read_text(encoding='utf-8')
            self.assertNotIn('countertrend', text, msg=f'{rel} unexpectedly references countertrend')
            if path.suffix == '.py':
                tree = ast.parse(text, filename=str(path))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertNotIn('countertrend', alias.name, msg=f'{rel} imports {alias.name}')
                    elif isinstance(node, ast.ImportFrom):
                        mod = node.module or ''
                        self.assertNotIn('countertrend', mod, msg=f'{rel} imports from {mod}')
                        for alias in node.names:
                            self.assertNotIn('countertrend', alias.name, msg=f'{rel} imports {alias.name}')

    def test_global_safety_gates_remain_locked(self):
        self.assertEqual(architecture.SAFETY['PIT_VALID'], 0)
        self.assertEqual(architecture.SAFETY['STEP05_REAL_FORECAST'], 'ABSTAIN')
        self.assertEqual(architecture.SAFETY['STEP06_REAL_ROUTE'], 'WAIT')
        self.assertEqual(architecture.SAFETY['FORMAL_TRADE_PERMISSION'], 'DENY')
        self.assertEqual(architecture.SAFETY['AUTO_TRADE'], 'PROHIBITED')


if __name__ == '__main__':
    unittest.main(verbosity=2)
