# Security policy

## Reporting a problem

If you find a security problem in this project, please open an issue on this repository and describe it
without posting working exploit details or any secrets. I will read it and reply when I can. This is a
personal project, so there is no guaranteed response time.

## Scope

I only support the latest commit on `main`. This is an educational project: the code is single-process
building blocks, not a deployable service. Reports are welcome for anything that lets crafted input (a URL,
an alias, a key) cause a wrong redirect, an overwritten link, a crash, a hang or unbounded memory use.

The threats I considered, and the defences, are listed in the **Security** sections of the design documents
in `docs/` and in the README.
