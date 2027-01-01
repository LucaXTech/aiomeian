# Contributing to aiomeian

Contributions to both supported panel families are welcome.

- Open an issue describing the panel family, firmware version, relevant component version and observed behavior. Keep the report free of real network addresses, identifiers and secrets.
- Keep the legacy local client and the MK7 remote integration separate; they have different protocols and access semantics.
- Add a synthetic fixture or offline regression test for new behavior.
- Do not weaken read-only defaults, explicit command policies, freshness semantics or unknown-state handling.
- Preserve applicable license and copyright notices. See the [root license](LICENSE) and [MK7 notices](integrations/ialarm-mk/NOTICE.md).
- Run the privacy scanner and the component's test suite before opening a pull request.

See [README.md](README.md) and the [MK7 development guide](integrations/ialarm-mk/README.md) for test commands. Never attach credentials or raw dumps to issues or pull requests.
