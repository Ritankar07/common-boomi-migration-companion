# microservice-source/

Java / .NET / Python microservices to migrate to Boomi: one subfolder per service or repository.

Two ways to bring code in:

- **Copy it in** and run `/source-connect`, then choose 6:
  ```
  mkdir microservice-source\order-service      (then copy the source tree in)
  ```
- **Clone it from Git** with `/repo-connect`:
  ```
  python scripts/repo_connect.py --repo https://github.com/acme/order-service --branch main
  ```
  The clone is shallow and git-ignored (not committed here). Its origin, branch and commit SHA are
  recorded in `repo-source.json` for traceability. Credentials never go in the URL: use your git
  credential helper, SSH key or `gh auth login`.

Include build files (`pom.xml`, `build.gradle`, `*.csproj`, `requirements.txt` /
`pyproject.toml`) and config files (`application*.yml`, `appsettings*.json`, `.env.example`).
Config values are never read. Keys become placeholders. Remove real secrets before committing a
copied tree.

`scripts/microservice_parser.py <folder> --outline` lists:
- every endpoint, scheduled job and message listener, with its score and the code it reaches;
- the proposed `MAIN_` / `Common_` / API Service Component layout.

See `.github/sources/microservice.md`.
