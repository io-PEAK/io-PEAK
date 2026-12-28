# Profile artwork

All SVGs are generated locally from GitHub data. The README uses theme-aware pictures and contains no third-party stat or language-card service (the existing profile views counter is retained).

## Choose featured public repositories

```sh
python3 scripts/select_projects.py --list
python3 scripts/select_projects.py rewbit noeur-sarvam dotfiles
```

Choose one to six public repositories. The command updates only the featured-project block in README.md; both theme variants already live in `assets/playground/projects/`.

The complete 17-repository local illustration catalog, including private repository artwork, is at `~/Downloads/io-peak-repo-components/index.html`. All project illustrations have their own looping motion. Private repo artwork is deliberately **not** stored in this public repository. Only publish a private repository name or artwork if you intend to disclose it.

## Refresh the data

```sh
GH_TOKEN="$(gh auth token)" python3 scripts/render_playground.py --catalog-dir ~/Downloads/io-peak-repo-components
```

Use a GitHub owner token with repository access; do not write or commit a token. Opened pull requests/issues and authored commits are GitHub search totals for the calendar date range; review totals count submitted review records. These counts use different attribution rules from the contribution calendar, so they need not sum to the calendar contribution total. Language percentages use bytes in owned, non-fork repositories, including private repos (not a measure of skill). The calendar includes aggregate private contribution counts. Purple tiles are actual highest-intensity contribution days. Their celebration shows points earned from the day's actual contribution count. Each distinct landed day scores once per animation cycle; the score resets when the loop repeats. Cape flights are short and transit tiles do not earn points.

The stats and language shares include aggregate private information only; private names/descriptions/assets are omitted from this repository. The daily Refresh profile artwork workflow runs at 00:17 UTC (05:47 IST) and can also be dispatched manually from Actions. It uses the existing repository GH_TOKEN secret, runs the generator and tests before committing only public artwork, and leaves the previous good artwork in place if any API call or test fails. It becomes active when the workflow is pushed to the default branch.
