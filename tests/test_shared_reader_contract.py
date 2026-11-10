"""Optional three-owner reader-contract drift tests, without runtime claims."""
import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location('shared_contract', ROOT/'tools/check_shared_reader_contract.py')
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class SharedReaderContractTests(unittest.TestCase):
    def test_matching_sources_and_source_drift(self):
        with tempfile.TemporaryDirectory() as temp:
            roots = {}
            for label in ('architect','orchestrator','spek'):
                root = Path(temp)/label
                folder = root/'integrations/konstellation_light'
                folder.mkdir(parents=True)
                (folder/'contract.py').write_text('read only\n',encoding='utf-8')
                (folder/'contract.schema.json').write_text('{}\n',encoding='utf-8')
                roots[label]=root
            result=MOD.check_repositories(roots)
            self.assertEqual(result['status'],'MATCHED_SOURCE_BYTES')
            self.assertFalse(result['runtime_qualified'])
            self.assertFalse(result['publication_authorized'])
            (roots['spek']/'integrations/konstellation_light/contract.py').write_text('modified\n',encoding='utf-8')
            self.assertEqual(MOD.check_repositories(roots)['status'],'BLOCKED')
            (roots['spek']/'integrations/konstellation_light/contract.py').unlink()
            self.assertEqual(MOD.check_repositories(roots)['status'],'BLOCKED')


if __name__ == '__main__':
    unittest.main()
