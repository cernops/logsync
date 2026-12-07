# Specific for RHEL/Alma 9 at CERN

Name:           logsync
Version:        2.4.0
Release:        1%{?dist}
Summary:        Drain redirected HTCondor UserLog files to their intended destination

License:        Apache-2.0
URL:            https://github.com/cernops/logsync
Source:         %{name}-%{version}.tgz

BuildArch:      noarch
BuildRequires:  python3.14
BuildRequires:  python3.14-pytest
BuildRequires:  systemd-rpm-macros
Requires:       python3.14
%{?systemd_requires}

%description
Logsync drains redirected HTCondor UserLog files while the schedd and
shadows continue to append new records. It durably copies complete records
to their intended destinations, frees copied ranges with hole punching,
and collects fully drained source files when no writer has them open.
It can reuse the HTCondor-managed keyring credentials when accessing AFS.

%prep
%autosetup -n %{name}-%{version}

%build

%install
install -d %{buildroot}%{_prefix}/lib/python3.14/site-packages
cp -a src/logsync %{buildroot}%{_prefix}/lib/python3.14/site-packages/

install -Dpm 0755 bin/logsync %{buildroot}%{_bindir}/logsync

%check
#PYTHONPATH=src %%{_bindir}/python3.14 -m unittest discover -b -s tests/unittests -t .
#PYTHONPATH=src %%{_bindir}/python3.14 -m pytest -q tests/pytests
PYTHONPATH=%{buildroot}%{_prefix}/lib/python3.14/site-packages %{buildroot}%{_bindir}/logsync --help >/dev/null

%postun
%systemd_postun_with_restart logsync.service

%files
%license LICENSE
%doc NOTICE README.md docs/README.md docs/METRICS.md
%{_bindir}/logsync
%{_prefix}/lib/python3.14/site-packages/logsync/

%changelog
* Mon Dec 07 2026 Panagiotis Gkonis <panagiotis.gkonis@cern.ch> - 2.4.0-1
- Support per-prefix user dir sharding

* Mon Dec 07 2026 Panagiotis Gkonis <panagiotis.gkonis@cern.ch> - 2.3.1-1
- Treat missing HTCondor user keyring as warning

* Mon Nov 09 2026 Panagiotis Gkonis <panagiotis.gkonis@cern.ch> - 2.3.0-1
- Metrics: hide some operations by default (--full-op-metrics to undo)
- Metrics: add CLI argument --no-user-metrics
- Corrections in docs/METRICS.md

* Mon Nov 09 2026 Panagiotis Gkonis <panagiotis.gkonis@cern.ch> - 2.2.0-1
- Rename some CLI arguments (old names kept as aliases)
- Add --delete-older-than
- Rework part of docs/README.md
- Use generic makefile

* Wed Oct 07 2026 Panagiotis Gkonis <panagiotis.gkonis@cern.ch> - 2.1.1-1
- Remove outdated default in docs
- Do not resolve (realpath) source symlinks; follow blindly
- Speed up _find_start_of_data()

* Mon Oct 05 2026 Panagiotis Gkonis <panagiotis.gkonis@cern.ch> - 2.1.0-1
- Add --dest-validation param, allowing cross-user logs if --use-effective-identity
- cleanup leftover rpmlint.out

* Fri Aug 21 2026 Panagiotis Gkonis <panagiotis.gkonis@cern.ch> - 2.0.0-1
- Documentation updates
- CI: make non-koji rpm build manual
- Do not run root tests by doing eval on strings of python code
- Use neutral keyring during global phases and exit upon fatal euid/egid switch failure
- Remove --test-access
- Supplementary group support
- Exceptions when restoring effective identity should be fatal
- Un-join user AFS token when done, just in case
- Fix euid/egid switch ordering and add root tests
- Switch euid/egid at beginning of user loop
- Switch to euid/egid instead of fsuid/fsgid
- Write as target user - GPT 5.6 Sol (medium)
- Release under license Apache 2.0

* Fri Aug 14 2026 Panagiotis Gkonis <panagiotis.gkonis@cern.ch> - 1.0.3-1
- Restart logsync.service upon package update (if exists)

* Fri Aug 14 2026 Panagiotis Gkonis <panagiotis.gkonis@cern.ch> - 1.0.2-1
- Metrics: make global phase sleep always present

* Fri Aug 14 2026 Panagiotis Gkonis <panagiotis.gkonis@cern.ch> - 1.0.1-1
- Shuffle user's logs on each pass to avoid starvation

* Tue Aug 11 2026 Panagiotis Gkonis <panagiotis.gkonis@cern.ch> - 1.0.0-1
- Initial release
