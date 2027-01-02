import unittest
from unittest.mock import patch

from score_callers import blood_files


class BloodCallerScoreTests(unittest.TestCase):
    @patch('score_callers.invoke')
    def test_multiple_definitions_use_each_rows_destination_and_follow_cursor(self, invoke):
        invoke.side_effect = [
            ('''bloodcg callers parse
total=4 returned=3 truncated=true remaining=1 cursor=1:7
d=./src/
f0=index.ts
f1=parser.ts
f2=other.ts
---
from=parseInput@f0:30 to=parse@f1:5..80
from=index@f0:40 to=parse@f1:81..100
from=other@f2:23 to=parse@f2:5..20
''', 1, 100),
            ('''bloodcg callers parse
total=4 returned=1 truncated=false remaining=0
d=./src/
f0=./bench/parse.ts
f1=parser.ts
---
from=f0:6 to=parse@f1:5..80
''', 2, 100),
        ]

        files, elapsed, size = blood_files('bloodcg', '.', {'name': 'parse', 'file': 'src/parser.ts'})

        self.assertEqual(files, {'src/index.ts', 'bench/parse.ts'})
        self.assertEqual((elapsed, size), (3, 200))
        self.assertEqual(invoke.call_args.args[0][-2:], ['--cursor', '1:7'])

    @patch('score_callers.invoke')
    def test_single_definition_uses_focus_for_rows_without_destinations(self, invoke):
        invoke.return_value = ('''bloodcg callers parse
focus=parse@./src/parser.ts:5..80
total=1 returned=1 truncated=false remaining=0
d=./src/
f0=index.ts
---
from=run@f0:30
''', 1, 100)

        target = {'name': 'parse', 'file': 'src/parser.ts'}
        self.assertEqual(blood_files('bloodcg', '.', target)[0], {'src/index.ts'})
        self.assertEqual(blood_files('bloodcg', '.', {**target, 'file': 'src/other.ts'})[0], set())


if __name__ == '__main__':
    unittest.main()
