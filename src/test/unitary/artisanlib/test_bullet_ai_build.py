"""Check the generated macOS distribution's TLS retention rules."""

import ast
import importlib.util
from pathlib import Path
import unittest


class BuildTests(unittest.TestCase):
    def test_both_architectures_retain_the_native_https_backend(self):
        root = Path(__file__).resolve().parents[4]
        spec = importlib.util.spec_from_file_location('bullet_ai_build_spec', root / '.ci/prepare-bullet-ai-spec.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        source = (root / 'src/artisan-mac.spec').read_text()
        for architecture in ('arm64', 'x86_64'):
            with self.subTest(architecture=architecture):
                adapted = module.prepare_spec(source, architecture)
                assignments = {}
                for node in ast.parse(adapted).body:
                    if isinstance(node, ast.Assign):
                        for target in node.targets:
                            if isinstance(target, ast.Name) and target.id in ('qt_plugin_dirs', 'qt_plugin_files'):
                                assignments[target.id] = ast.literal_eval(node.value)
                self.assertIn('tls', assignments['qt_plugin_dirs'])
                self.assertIn('libqsecuretransportbackend.dylib', assignments['qt_plugin_files'])
                self.assertNotIn('libqopensslbackend.dylib', assignments['qt_plugin_files'])
                self.assertIn(f"target_arch='{architecture}'", adapted)


if __name__ == '__main__':
    unittest.main()
