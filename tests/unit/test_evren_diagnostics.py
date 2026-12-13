"""Offline coverage for persistent safe diagnostics and stage correlation."""
import logging
from pathlib import Path
import unittest
import uuid

from agents.mevzuat_rag import evren_runtime as runtime


class DiagnosticTests(unittest.TestCase):
    def test_nested_pipeline_context_restores_parent_and_clears_after_request(self):
        self.assertEqual(runtime._pipeline_id.get(), 'none')
        with self.assertLogs(runtime.logger, level='INFO') as logs:
            with runtime.pipeline_context() as parent:
                self.assertEqual(runtime._pipeline_id.get(), parent)
                with runtime.pipeline_context() as child:
                    self.assertNotEqual(child, parent)
                self.assertEqual(runtime._pipeline_id.get(), parent)
        self.assertEqual(runtime._pipeline_id.get(), 'none')
        self.assertIn('pipeline_id=' + parent, '\n'.join(logs.output))

    def test_persistent_diagnostics_survive_root_warning_and_are_bounded(self):
        loggers = [logging.getLogger(name) for name in ('evren-runtime', 'biltek-api')]
        originals = [(log, list(log.handlers), log.level) for log in loggers]
        parent = Path(__file__).resolve().parents[2] / 'storage' / 'diagnostics'
        parent.mkdir(parents=True, exist_ok=True)
        directory = parent / ('test-' + uuid.uuid4().hex)
        self.assertTrue(directory.resolve().is_relative_to(parent.resolve()))
        directory.mkdir()
        try:
            try:
                runtime.configure_diagnostics(directory)
                runtime.configure_diagnostics(directory)
                for log in loggers:
                    handlers = [h for h in log.handlers if getattr(h, '_evren_diagnostics', False)]
                    self.assertEqual(len(handlers), 1)
                    self.assertEqual(handlers[0].maxBytes, 1_000_000)
                    self.assertEqual(handlers[0].backupCount, 2)
                with runtime.pipeline_context():
                    pass
                text = (Path(directory) / 'evren_requests.log').read_text(encoding='utf-8')
                self.assertIn('pipeline_start', text)
                self.assertIn('pipeline_end', text)
            finally:
                for log, handlers, level in originals:
                    for handler in list(log.handlers):
                        if handler not in handlers:
                            log.removeHandler(handler)
                            handler.close()
                    log.setLevel(level)
        finally:
            # Delete only this test's one known log; no recursive cleanup.
            (directory / 'evren_requests.log').unlink(missing_ok=True)
            directory.rmdir()


if __name__ == '__main__':
    unittest.main()
