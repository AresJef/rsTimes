"""Check the final metadata written for each example environment using independent inputs."""

import json
from pathlib import Path
import runpy
import tempfile
import unittest

CHECK_SITE = Path(__file__).with_name('check_site.py')
GOOD = 'a' * 64
OLD = 'b' * 64
SOURCE = 'c' * 40
NATIVE = 'd' * 64


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding='utf-8')


class PackageBindings(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.site = self.root / 'site'
        self.producers = self.root / 'producers'
        self.filename = 'rstimes-9.8.7-cp313-cp313-macosx_11_0_arm64.whl'
        self.identity = dict(
            product_version='9.8.7',
            source_commit=SOURCE,
            wheel_filename=self.filename,
            wheel_sha256=GOOD,
            native={'_native.so': NATIVE},
        )
        self.release = dict(
            version='9.8.7',
            source_commit=SOURCE,
            files={
                self.filename: dict(
                    packagetype='bdist_wheel', sha256=GOOD, native='rstimes/_native.so', native_sha256=NATIVE
                )
            },
        )
        self.profile_names = {'full', 'optional-exports'}
        self.manifest = dict(
            version='9.8.7',
            source_commit=SOURCE,
            wheels=[
                dict(filename=self.filename, sha256=GOOD, native='rstimes/_native.so', native_sha256=NATIVE)
            ],
        )
        self.paths = ['_meta/build.json', '9.8.7/_meta/build.json']
        for profile in self.profile_names:
            write(self.producers / ('docs-evidence-' + profile) / 'identity.json', self.identity)
        self.build = dict(
            product_version='9.8.7',
            source_commit=SOURCE,
            workflow_url='https://example.invalid/run',
            package=dict(
                self.identity, profile_identities={p: dict(self.identity) for p in self.profile_names}
            ),
        )
        for name in self.paths:
            write(self.site / name, self.build)

    def problems(self, *, workers=True, manifest=True):
        gate = runpy.run_path(str(CHECK_SITE))['package_binding_problems']
        return gate(
            self.site,
            self.release,
            self.profile_names,
            self.producers if workers else None,
            self.manifest if manifest else None,
        )

    def mutate(self, name, field, value, role='optional-exports'):
        path = self.site / name
        data = json.loads(path.read_bytes())
        target = data['package'] if role is None else data['package']['profile_identities'][role]
        target[field] = value
        write(path, data)

    def test_clean(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(self.problems(workers=False, manifest=False), [])

    def test_same_name_old_wheel_each_location_individually(self):
        for path in self.paths:
            with self.subTest(path=path):
                self.mutate(path, 'wheel_sha256', OLD)
                errors = self.problems()
                self.assertEqual(len(errors), 1, errors)
                for expected in (path, '9.8.7', 'optional-exports', 'wheel_sha256', GOOD, OLD):
                    self.assertIn(expected, errors[0])
                self.assertEqual(self.problems(workers=False, manifest=False), errors)
                write(self.site / path, self.build)

    def test_primary_source_and_native_are_checked(self):
        for field, old in [
            ('source_commit', 'e' * 40),
            ('native', {'_wrong.so': NATIVE}),
            ('wheel_filename', 'wrong.whl'),
        ]:
            with self.subTest(field=field):
                self.mutate(self.paths[0], field, old, role=None)
                self.assertTrue(any(field in row and self.paths[0] in row for row in self.problems()))
                write(self.site / self.paths[0], self.build)

    def test_requires_all_registered_profiles_in_each_formal_metadata(self):
        target = self.site / self.paths[1]
        build = json.loads(target.read_bytes())
        build['package']['profile_identities'].pop('optional-exports')
        write(target, build)
        problems = self.problems()
        self.assertTrue(any(self.paths[1] in row and 'optional-exports' in row for row in problems))

    def test_valid_but_wrong_wheel_must_match_the_worker_for_that_profile(self):
        second = self.filename.replace('arm64', 'x86_64')
        self.release['files'][second] = dict(self.release['files'][self.filename], sha256=OLD)
        self.manifest['wheels'].append(dict(self.manifest['wheels'][0], filename=second, sha256=OLD))
        self.mutate(self.paths[1], 'wheel_filename', second)
        self.mutate(self.paths[1], 'wheel_sha256', OLD)
        errors = self.problems()
        self.assertTrue(
            any(
                'optional-exports' in row
                and 'wheel_filename' in row
                and self.filename in row
                and second in row
                for row in errors
            )
        )

    def test_sealed_manifest_has_independent_authority(self):
        self.manifest['wheels'][0]['sha256'] = OLD
        self.assertTrue(any('wheel_sha256' in row and GOOD in row and OLD in row for row in self.problems()))

    def test_missing_worker_cannot_qualify_the_serialized_profile(self):
        (self.producers / 'docs-evidence-optional-exports' / 'identity.json').unlink()
        issues = self.problems()
        self.assertEqual(len(issues), 1)
        self.assertIn('worker optional-exports', issues[0])

    def test_local_partial_preview_can_verify_its_available_profiles(self):
        for path in self.paths:
            data = json.loads((self.site / path).read_bytes())
            data['workflow_url'] = None
            del data['package']['profile_identities']['optional-exports']
            write(self.site / path, data)
        self.assertEqual(self.problems(workers=False, manifest=False), [])


if __name__ == '__main__':
    unittest.main()
