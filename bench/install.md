# First-run setup compared with SpannerCG

Measured on Apple silicon on January 2, 2027. The stopping point for CLI installation is an invokable binary. The stopping point for a useful query is an actual caller result. These two checkpoints have different prerequisites.

| Checkpoint | BloodCG native release | SpannerCG 0.1.19 |
| --- | --- | --- |
| Install CLI | One shell command with curl and a SHA-256 utility. Add the install directory to PATH if needed. | One npm command once a supported Node.js version and npm are installed. |
| First code query | Run `bloodcg index .` and a query in a local checkout. | The documented managed path requires credentials and a connection to a Spanner instance with an onboarded repository. Spanner Omni has its own setup path. |
| Agent integration | Register the stdio command `bloodcg mcp` in the client and use the indexed repository as its working directory. | Codex and Claude Code marketplace plugins provide agent setup. The connect flow can also register the server. |

[SpannerCG CLI installation and setup](https://github.com/cloudspannerecosystem/spannercg#install-the-cli-platform-team-and-other-coding-agents)

SpannerCG installed in **6.31 seconds** in one run using Node.js 25.9.0 and a fresh npm global prefix with the existing npm cache. npm reported 214 packages, and `spannercg --version` returned `0.1.19`. This excludes installing Node.js, cloud sign-in and connecting to a backend.

```sh
prefix=$(mktemp -d)
/usr/bin/time -p npm install --global --prefix "$prefix" @google-cloud/spannercg@0.1.19
"$prefix/bin/spannercg" --version
```

BloodCG 0.1.0 installed in **2.47 seconds** in one run on Apple silicon with a fresh home directory. This includes downloading the public installation script, binary and checksum from GitHub. The installed CLI indexed a TypeScript fixture and returned the expected caller. Live installs and caller queries also passed in Ubuntu 24.04 containers on ARM64 and x86-64.

The SpannerCG timing uses npm with its existing cache and excludes backend setup. The BloodCG timing uses GitHub Releases and excludes indexing. These are individual observations of the documented install paths under different download and cache conditions.

See the [SpannerCG index performance benchmark](https://skyvis-my.github.io/bloodcg/benchmarks/) for indexing and query measurements.
