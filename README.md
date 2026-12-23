# Savings account data

A daily snapshot of Australian savings account rates and bonus conditions, taken from the public Consumer Data
Right (CDR) product APIs that banks must provide. It is tidied into one documented format and published as plain
JSON files.

It holds bank product data only. There is no user data here, and there never will be.

> This data shows information published by banks. It is not financial advice and does not consider your
> circumstances. Banks set their own rates and rules and can change them at any time, so details may be out of date
> or wrong. Always confirm with your bank before you act. To the extent the law allows, we accept no responsibility
> for loss caused by relying on this information. Not affiliated with or endorsed by any bank. Not every
> bank or product is included.

## Published files

| File | What it is |
|---|---|
| [manifest.json](https://androidua.github.io/ratekeeper-data/manifest.json) | Small file to check first: versions, counts, fingerprints, and when each bank last answered |
| [products.json](https://androidua.github.io/ratekeeper-data/products.json) | Every account that pays interest |
| [changes.json](https://androidua.github.io/ratekeeper-data/changes.json) | What changed in the last 90 days |

The format is described in [schema/products.schema.json](schema/products.schema.json). Rates are decimal text:
`"0.054"` means 5.40% p.a.

## Run it yourself

You need [uv](https://docs.astral.sh/uv/), which also handles Python for you.

```bash
git clone https://github.com/androidua/ratekeeper-data.git
```

```bash
cd ratekeeper-data
```

```bash
uv sync
```

```bash
uv run cdr-savings run
```

That calls every bank once (about 3 minutes), then writes `data/`, `public/` and `reports/survey.md`.

## Where things are

| Folder | What's in it |
|---|---|
| `config/` | Names, URLs, limits and the survey list. The app name lives only in `config/project.toml` |
| `src/cdr_savings/` | The pipeline |
| `schema/` | The published format, as JSON Schema |
| `overrides/` | Conditions checked by a person, one file per product |
| `data/` | The latest snapshot and every change found. Its git history is the rate history |
| `reports/survey.md` | How ready 30 of the main accounts are |
| `docs/` | [Roadmap](docs/ROADMAP.md) and [decisions](docs/DECISIONS.md) |

## Spotted a mistake?

Open an issue with the account name and a link to the bank's page. Bank wording is shown exactly as the bank
published it, so some mistakes need to be fixed by the bank.
