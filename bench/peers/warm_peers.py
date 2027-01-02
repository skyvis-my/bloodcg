"""Run the same caller target list against persistent peer MCP sessions."""
import argparse
import json
import os
from pathlib import Path
import re
import statistics

from warm_graph import connect, timed


def query_for(tool, target, repo):
    if tool == 'bloodcg':
        return 'bloodcg_query', {
            'op': 'callers', 'name': target['name'], 'limit': 500, 'brief': True, 'budget_tokens': 1024,
        }
    if tool == 'codegraph':
        return 'codegraph_callers', {'symbol': target['name'], 'file': target['file'], 'limit': 1000}
    return 'cypher', {
        'repo': str(repo),
        'statement': 'MATCH (a)-[r:CodeRelation]->(b) WHERE r.type = "CALLS" AND '
                     'b.name = $name AND b.filePath = $file RETURN DISTINCT a.filePath AS source',
        'params': {'name': target['name'], 'file': target['file']},
    }


def run_query(session, tool, name, args):
    response, total_bytes = session.tool(name, args)
    if tool != 'bloodcg':
        return total_bytes
    seen = set()
    while True:
        text = response['content'][0]['text']
        cursor = re.search(r'\bcursor=(\d+:\d+)', text)
        if not cursor:
            if 'truncated=true' in text:
                raise RuntimeError(f'Missing cursor: {args["name"]}')
            return total_bytes
        if cursor[1] in seen:
            raise RuntimeError(f'Repeated cursor: {args["name"]}')
        seen.add(cursor[1])
        response, payload = session.tool(name, {**args, 'cursor': cursor[1]})
        total_bytes += payload


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('indexes', 'scores', 'output', 'bloodcg', 'codegraph', 'gitnexus'):
        parser.add_argument(name, type=lambda path: Path(path).absolute())
    parser.add_argument('--trial', type=int, default=2)
    parser.add_argument('--only-bloodcg', action='store_true')
    args = parser.parse_args()
    commands = {
        'bloodcg': [args.bloodcg, 'mcp'],
        'codegraph': [args.codegraph, 'serve', '--mcp', '--no-telemetry'],
        'gitnexus': [args.gitnexus, 'mcp'],
    }
    if args.only_bloodcg:
        commands = {'bloodcg': commands['bloodcg']}
    scores = json.loads(args.scores.read_text())
    output = {}
    for corpus, data in scores.items():
        output[corpus] = {}
        for tool, command in commands.items():
            print(corpus, tool, flush=True)
            state = args.indexes / corpus / tool / str(args.trial)
            repo = state / 'repo'
            env = dict(os.environ, DO_NOT_TRACK='1', CODEGRAPH_NO_UPDATE_CHECK='1',
                       CODEGRAPH_NO_DAEMON='1', CODEGRAPH_MCP_TOOLS='callers',
                       GITNEXUS_HOME=str(state / 'gitnexus'))
            calls = [query_for(tool, target, repo) for target in data['targets']]
            with connect(command, repo, state, env) as session:
                for name, query in calls:
                    run_query(session, tool, name, query)
                samples = []
                for _ in range(3):
                    for name, query in calls:
                        payload, resources = timed(lambda: run_query(session, tool, name, query),
                                                   [session.process.pid])
                        samples.append({**resources, 'response_bytes': payload})
                output[corpus][tool] = {
                    'samples': samples,
                    'median': {key: statistics.median(row[key] for row in samples) for key in samples[0]},
                }
            args.output.write_text(json.dumps(output, indent=2) + '\n')


if __name__ == '__main__':
    main()
