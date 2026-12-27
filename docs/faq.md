# Frequently Asked Questions

## What does askback test?

Askback tests deployed conversational agents over the wire. It covers multi-turn conversations and cross-user cases, and it reports results with a CI friendly exit code.

## Where should I start?

Read `GETTING_STARTED.md` for setup and first use. The `examples` directory shows practical configurations, and the `config` directory contains configuration material used by the project.

## Can I run askback in CI?

Yes. Askback is designed to produce an exit code that CI can check, so a failing conversation test can fail the pipeline. Keep credentials and other secrets in your CI secret store rather than in committed configuration files.

## Why does a conversation test fail intermittently?

Deployed agents can vary between runs, and network or service conditions can also change. Run the same case again, check whether the target service was healthy, and compare the full transcript before changing the test. If the failure repeats, reduce the case to the smallest conversation that still fails.

## How should I report a problem?

Search existing issues first. Include the askback version or commit, your operating system, the command you ran, a redacted configuration, the relevant transcript, and the result you expected. Never include API keys, tokens, or private conversation data in an issue.

## Where can I find contribution guidance?

See `CONTRIBUTING.md` for the contribution process and `CODE_OF_CONDUCT.md` for community expectations. For security concerns, follow `SECURITY.md` instead of opening a public issue with sensitive details.
