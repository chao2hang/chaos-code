import base64
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).parents[2]


def embedded_key(text, pattern):
    """The default signing key an installer ships with, or fail the test."""
    match = re.search(pattern, text, re.MULTILINE)
    if not match:
        raise AssertionError('no embedded CHAOS_SIGNING_PUBLIC_KEY default')
    return match.group(1)


class InstallerSignaturePolicyTests(unittest.TestCase):
    def test_unix_installer_fails_closed_without_sidecar_key_or_crypto(self):
        text = (ROOT / 'scripts/install.sh').read_text()
        self.assertIn('required signature sidecar unavailable', text)
        self.assertIn('CHAOS_SIGNING_PUBLIC_KEY is required', text)
        self.assertIn('signature verification needs an openssl with Ed25519 support', text)
        self.assertIn('CHAOS_SKIP_SIGNATURE', text)

    def test_unix_installer_probes_openssl_with_rfc8032_vector(self):
        # The backend is chosen by a self-test, not a version string: LibreSSL
        # builds advertise versions that do not say whether pkeyutl can verify
        # Ed25519. The probe must accept a known-good RFC 8032 vector and reject
        # a one-bit mutation of it, and openssl must be preferred over python.
        text = (ROOT / 'scripts/install.sh').read_text()
        self.assertIn('openssl_ed25519_usable', text)
        self.assertIn('openssl_ed25519_verify', text)
        good = '5VZDAMNgrHKQhuLMgG6CioSHfx645dl02HPgZSJJAVVfuIIVkKM7rMYeOXAc+bRr0lv18FlbviRlUUFDjnoQCw=='
        bad = '5VZDAMNgrHKQhuLMgG6CioSHfx645dl02HPgZSJJAVVfuIIVkKM7rMYeOXAc+bRr0lv18FlbviRlUUFDjnoQCg=='
        self.assertIn(good, text, 'install.sh lost the RFC 8032 self-test vector')
        self.assertIn(bad, text, 'install.sh lost the mutated-signature control')
        self.assertLess(text.index('SIGNATURE_BACKEND=openssl'),
                       text.index('SIGNATURE_BACKEND=python'),
                       'install.sh must try openssl before the python fallback')
        self.assertIn('signature OK (openssl)', text)
        self.assertIn('signature OK (python3 cryptography)', text)

    def test_windows_installer_verifies_without_python(self):
        # install.ps1 carries its own Ed25519 verifier (BigInteger group math)
        # and runs an RFC 8032 self-test before the download; needing Python
        # there again would be a regression of the whole point of this design.
        ps = (ROOT / 'scripts/install.ps1').read_text()
        self.assertNotIn('python', ps.lower(),
                         'install.ps1 must verify signatures without Python')
        self.assertIn('Invoke-Ed25519Verify', ps)
        self.assertIn('Test-Ed25519SelfTest', ps)

    def test_windows_installers_have_fail_closed_guards(self):
        ps = (ROOT / 'scripts/install.ps1').read_text()
        bat = (ROOT / 'scripts/install.bat').read_text()
        for text in (ps, bat):
            self.assertIn('CHAOS_SKIP_SIGNATURE', text)
            self.assertIn('CHAOS_SIGNING_PUBLIC_KEY', text)
        # The cmd-only direct fallback still verifies through python cryptography
        # (certutil cannot do Ed25519) and says where the no-Python path lives.
        self.assertIn('cryptography', bat)
        self.assertIn('required signature sidecar unavailable', bat)
        self.assertIn('install.ps1 path needs no Python', bat)
        self.assertIn('signature verification', ps.lower())
        self.assertIn('required', ps.lower())

    def test_every_installer_ships_the_same_public_key(self):
        # curl|bash has no key of its own, so a release whose sidecars verify under
        # key A cannot be installed by an installer holding key B. All three carry the
        # same value; scripts/verify-release-signature.sh checks it against a real
        # published release and scripts/install-sh-in-docker.sh checks it against the
        # CHAOS_SIGNING_PUBLIC_KEY repository variable.
        sh = embedded_key(
            (ROOT / 'scripts/install.sh').read_text(),
            r"^DEFAULT_SIGNING_PUBLIC_KEY='([^']+)'$",
        )
        ps = embedded_key(
            (ROOT / 'scripts/install.ps1').read_text(),
            r'^\$DefaultSigningPublicKey = "([^"]+)"$',
        )
        bat = embedded_key(
            (ROOT / 'scripts/install.bat').read_text(),
            r'CHAOS_SIGNING_PUBLIC_KEY=([^"\r\n]+)"',
        )
        self.assertEqual(sh, ps)
        self.assertEqual(sh, bat)
        # A bare ed25519 public key: 32 bytes, base64, no armor or whitespace.
        self.assertEqual(len(base64.b64decode(sh)), 32)

    def test_unix_installer_settles_the_key_before_downloading(self):
        # The artifact is 150 MB+. Prerequisite failures must precede the transfer,
        # otherwise a missing key costs the user a full download before saying so.
        text = (ROOT / 'scripts/install.sh').read_text()
        self.assertLess(
            text.index('require_signature_prerequisites\n'),
            text.index('USED_URL="$(download_github "$ORIGIN_URL"'),
            'install.sh must resolve the key and settle the verifier before downloading',
        )

    def test_windows_installer_settles_the_key_before_downloading(self):
        text = (ROOT / 'scripts/install.ps1').read_text()
        self.assertLess(
            text.index('$signingPubKey = $DefaultSigningPublicKey'),
            text.index('Download-GitHubFile -OriginUrl $originUrl'),
            'install.ps1 must resolve the key and run its self-test before downloading',
        )

    def test_windows_bat_settles_signature_prerequisites_before_downloading(self):
        # The cmd fallback reaches for python only because certutil cannot do
        # Ed25519; that prerequisite must be settled before the 150 MB transfer.
        text = (ROOT / 'scripts/install.bat').read_text()
        self.assertLess(
            text.index('where python >nul 2>&1'),
            text.index('call :download_github "%URL%" "%TMP%"'),
            'install.bat must check the verifier before downloading the artifact',
        )

    def test_unix_installer_calls_both_integrity_checks(self):
        # install.sh kept both checks in a function each, and the checksum one lost
        # its call site: every SHA256SUMS error message in the file stayed reachable
        # only in theory, and a clean install printed no 'checksum OK' line. Defining
        # a check is not running it, so assert on the call sites and on their order
        # relative to the point where the artifact becomes executable.
        text = (ROOT / 'scripts/install.sh').read_text()
        calls = {}
        for name in ('verify_checksum', 'verify_signature'):
            sites = re.findall(rf'^{name}[ \t]*$', text, re.MULTILINE)
            self.assertEqual(
                len(sites), 1,
                f'{name} must be called exactly once at the top level '
                f'(found {len(sites)} call sites)',
            )
            calls[name] = text.index(f'\n{name}\n')
        self.assertLess(
            calls['verify_checksum'], calls['verify_signature'],
            'install.sh checks the published digest before the signature',
        )
        self.assertLess(
            calls['verify_signature'], text.index('chmod +x "$TMP"'),
            'install.sh must finish both checks before making the artifact executable',
        )

    def test_script_installers_name_every_failed_candidate(self):
        # When every download candidate fails, which one actually answered is the
        # whole diagnosis: a proxy returning 200 with an HTML error page is a
        # different problem from DNS failing at a mirror, and both installers used to
        # print only the last attempt, which sent users off changing mirrors that were
        # never the issue. install.bat is deliberately absent -- a cmd subroutine
        # cannot carry per-candidate reasons back to the caller, so it names the URL
        # it gave up on and nothing more.
        sh = (ROOT / 'scripts/install.sh').read_text()
        ps = (ROOT / 'scripts/install.ps1').read_text()
        self.assertIn('why: ', sh, 'install.sh no longer reports per-candidate reasons')
        self.assertIn('!seen[$0]++', sh,
                      'install.sh must report each distinct reason, not each attempt')
        self.assertIn('why: ', ps, 'install.ps1 no longer reports per-candidate reasons')
        self.assertIn('Select-Object -Unique', ps,
                      'install.ps1 must report each distinct reason, not each attempt')

    def test_every_installer_reports_a_verified_digest(self):
        # The three installers verify the same release asset; each has to say so, in
        # the same words, on the path that runs (the .sh one is inside a function,
        # the other two inline).
        for name in ('install.sh', 'install.ps1', 'install.bat'):
            text = (ROOT / 'scripts' / name).read_text()
            self.assertIn('checksum OK', text, f'{name} never reports a verified digest')
            self.assertIn('CHAOS_SKIP_CHECKSUM', text,
                          f'{name} has no documented checksum escape hatch')
            self.assertIn('SHA256SUMS', text, f'{name} never consults SHA256SUMS')

if __name__ == '__main__':
    unittest.main()
