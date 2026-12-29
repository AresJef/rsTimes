"""Combine only the complete set of same-run, same-commit producer artifacts."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import runpy
import shutil

DOC = Path(__file__).resolve().parents[1]


def validate_projection(profile, path):
    projections = runpy.run_path(str(DOC / "_tools/ci_profile.py"))["projections"]
    if profile in projections:
        report = json.loads(path.read_text())
        if report.get("projection") != projections[profile] or report.get("status") != "pass":
            raise ValueError("Missing or wrong inventory projection for " + profile)


def validate_stub_audit(parser, path):
    audit = json.loads(path.read_text())
    if audit.get('strict_standalone_examples') is not True:
        parser.error('Installed public-stub examples require strict standalone mode')
    if audit.get('failed_example_blocks'):
        parser.error('Installed public-stub example blocks failed')
    if audit['missing'] or audit['example_failures'] or not audit['examples']:
        parser.error('Installed public-stub examples did not pass')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--repository', required=True)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--run-id', required=True)
    parser.add_argument('--run-attempt', required=True)
    args = parser.parse_args()
    profiles = set(json.loads((DOC / '_data/profiles.json').read_text())['profiles'])
    expected = profiles | {'inventory314', 'inventory315'}
    found, producers = {}, []
    for context_file in sorted(args.input.rglob('context.json')):
        context = json.loads(context_file.read_text())
        profile = context['profile']
        if profile not in expected or profile in found:
            parser.error('Unexpected or duplicate producer: ' + profile)
        for key in ('repository', 'commit', 'run_id', 'run_attempt'):
            if str(context[key]) != str(getattr(args, key)):
                parser.error('Evidence from a different workflow context: ' + key)
        if context['inventory_only'] is not (profile not in profiles):
            parser.error('Producer reported the wrong verification mode: ' + profile)
        producers.append(context)
        found[profile] = context_file.parent
    if set(found) != expected:
        parser.error('Missing producer artifacts: ' + ', '.join(sorted(expected - found.keys())))
    if args.output.exists() or any(p.is_symlink() for p in args.input.rglob('*')):
        parser.error('Output must be fresh and producer artifacts must not contain links')
    args.output.mkdir(parents=True)
    identity = json.loads((found['full'] / 'identity.json').read_text())
    validate_stub_audit(parser, found['full'] / 'stub-audit.json')
    binding = json.loads((DOC / '_data/source-checkout.json').read_text())
    target = json.loads((DOC / 'target.json').read_text())
    for kind in ('tag', 'sdist'):
        receipt = found['full'] / ('source-' + kind + '.json')
        proof = json.loads(receipt.read_text())
        source_kind = 'commit' if kind == 'tag' and target['status'] == 'candidate' else kind
        if (proof['status'] != 'pass' or proof['checked_from'] != source_kind
                or proof['source_commit'] != binding['source_commit']
                or proof['source_tag'] != binding['source_tag']
                or proof['checked_files'] != len(binding['source_files'])
                or proof['changed_files']):
            parser.error('Published source verification failed: ' + kind)
        shutil.copyfile(receipt, args.output / receipt.name)
    identity['profile_identities'] = {}
    receivers = {}
    for profile, directory in found.items():
        current = json.loads((directory / 'identity.json').read_text())
        if current['product_version'] != identity['product_version'] or current['stubs'] != identity['stubs'] or current['public_api_paths'] != identity['public_api_paths']:
            parser.error('Producers disagree about the public package or inventory')
        inventory = directory / 'inventory.json'
        validate_projection(profile, inventory)
        if profile not in profiles:
            if not inventory.exists():
                parser.error('Missing supported-Python inventory projection')
            continue
        identity['profile_identities'][profile] = current
        reports = directory / 'reports'
        if not reports.is_dir():
            parser.error('Missing actual page reports for ' + profile)
        for report_file in reports.rglob('*.json'):
            if json.loads(report_file.read_text())['profile'] != profile:
                parser.error('Report profile differs from its producer')
        shutil.copytree(reports, args.output / 'reports' / profile)
        observations = json.loads((directory / 'receivers.json').read_text())
        if observations.keys() & receivers.keys() or any(row['profile'] != profile for row in observations.values()):
            parser.error('Receiver observations have a duplicate case or a wrong producer: ' + profile)
        receivers.update(observations)
    shutil.copytree(found['full'] / 'stubs', DOC / '_stubs', dirs_exist_ok=True)
    (args.output / 'identity.json').write_text(json.dumps(identity, indent=2) + '\n')
    (args.output / 'receivers.json').write_text(json.dumps(receivers, indent=2) + '\n', encoding='utf-8')
    count_successes = runpy.run_path(str(DOC / '_tools/evidence_counts.py'))['count_successes']
    registry = {case['id']: case for case in json.loads((DOC / '_data/examples.json').read_text())['examples']}
    counts = count_successes(args.output / 'reports', registry, producers)
    (args.output / 'counts.json').write_text(json.dumps(counts, indent=2) + '\n', encoding='utf-8')
    (args.output / 'context.json').write_text(json.dumps(dict(repository=args.repository, commit=args.commit,
        run_id=args.run_id, run_attempt=args.run_attempt, producers=sorted(found)), indent=2) + '\n')
    print(json.dumps({'producers': len(found), 'page_profiles': len(profiles), 'actual_native_identities_kept_separate': True}))


if __name__ == '__main__':
    main()
