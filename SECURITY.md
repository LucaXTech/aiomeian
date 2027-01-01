# Security policy

This project communicates with physical alarm systems. Use it only with systems you are authorized to manage. Treat stale, unknown and unavailable state as unverified, and test changes with offline emulators before deploying to a real system.

## Reporting a vulnerability

Do not open a public issue containing credentials, private network information, device identifiers, diagnostic dumps, or unpublished vulnerability details. Use GitHub's private vulnerability reporting if available; otherwise contact the maintainer privately through the profile. For a vulnerability in the panel or vendor service itself, contact the manufacturer through its official support channels.

Provide the affected component, version, a minimal synthetic reproduction and the expected security impact. Remove personal and installation-specific information. Do not run unauthorized tests against third-party devices or services.

Legacy panel transports have limited security guarantees; keep them isolated and do not expose them to the Internet. MK7 depends on a vendor-hosted authenticated service. This community project is not a certified alarm monitoring service.
