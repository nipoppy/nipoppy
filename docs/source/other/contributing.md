# Contributing

> [!IMPORTANT]
> The Nipoppy development team hosts biweekly meetings on Discord to review issues and PRs requiring attention and plan priorities for the near future.
>
> This is a perfect opportunity to get more involved with the development of Nipoppy.
> Anyone is welcome to join these "open dev meetings".
> See the event on the [Nipoppy Discord server](https://discord.gg/dQGYADCCMB) for exact meeting times.

> [!WARNING]
> Ensure you read [our policy on AI-generated content](#use-of-generative-ai).

Nipoppy is under active development, and we welcome outside contributions! All contributors and community members are expected to follow our [Code of Conduct](code_of_conduct.md).

Below are some guidelines that could be helpful for potential contributors.

## All contributors

This project follows the [all-contributors](https://allcontributors.org) specification. Contributors of any kind are acknowledged on the [Team](team.md#contributors) page. The `all-contributors` bot can be used to update the list of contributors -- instructions can be found in the [`all-contributors` bot documentation](https://allcontributors.org/en/bot/usage/).

## Contributing through GitHub

Nipoppy development happens on [GitHub](https://github.com/). You will need an account to participate in issue threads and contribute code. Instructions for setting up an account can be found in the [GitHub documentation](https://docs.github.com/en/get-started/start-your-journey/creating-an-account-on-github).

## Identifying an issue to work on

The best way to get started contributing is to explore the list of open issues in our [GitHub repository](https://github.com/nipoppy/nipoppy/issues).

When you are ready to contribute, we welcome you to join the conversation through one of these issues, or open a new issue referencing a change you would like to see or contribute. Ensuring that a relevant issue is open before you start contributing code is important because it allows others in the project to discuss your idea and tell you where your contribution would be the most helpful.

- **If the issue you want to work on already exists**: Comment on the open issue to indicate you would like to work on it, along with any clarification/implementation questions you have
  - **Wait to be assigned**: Please wait until a maintainer assigns you to the issue before starting work.
  - If someone is already [assigned to the issue](https://docs.github.com/en/issues/tracking-your-work-with-issues/assigning-issues-and-pull-requests-to-other-github-users), the task is actively being worked on and a solution will soon be proposed. Feel free to share some helpful resources or pointers that may be interesting to the person who is working the issue, and/or check back in a couple of days.

- **If the issue you want to work on does not exist**: Open a new issue describing your proposed change and why it is necessary/beneficial. The more detail here, the better!
  - This allows members of the Nipoppy developer team to confirm that you will not be overlapping with currently active work and that everyone is on the same page about the task to be accomplished. Wait until the proposed change is discussed and the issue is assigned to you before starting work.

If you would like to contribute but are not sure where to start, we recommend looking for open issues with the following labels:

- ![good first issue](https://img.shields.io/github/labels/nipoppy/nipoppy/good%20first%20issue) *Issue that is good for a new or beginner contributor, as it does not involve a steep learning curve or advanced understanding of the codebase. (Please note: if you're a seasoned contributor, we would appreciate if you could select a different issue to work on to keep these available for less experienced folks!)*

<!-- ![PR welcome](https://img.shields.io/github/labels/neurobagel/planning/PR%20welcome)
*Issue that is not an internal priority, but external pull requests to address it are welcome.*

![quick fix](https://img.shields.io/github/labels/neurobagel/planning/quick%20fix):
*Issue that should involve minimal planning or implementation work, given an understanding of the relevant code.* -->

## Developer environment setup

> [!TIP]
> You should use a Python environment dedicated to Nipoppy development (see the [Python environment instructions](#python-env-instructions)).

First, [fork](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/working-with-forks/fork-a-repo) the [repository](https://github.com/nipoppy/nipoppy) on GitHub.

Then, in a Terminal window, clone the repository and **install it with `dev` dependencies** (requires `pip >= 25.1`):

```{code-block} console
$ git clone https://github.com/nipoppy/nipoppy.git
$ cd nipoppy
$ pip install -e . --group dev
```

Alternatively, if using [`uv`](https://docs.astral.sh/uv/), `uv sync` creates a virtual environment and installs the package along with the `dev` dependency group automatically:

```{code-block} console
$ uv sync
```

Set up [`prek`](https://prek.j178.dev/) (a faster drop-in replacement for [`pre-commit`](https://pre-commit.com/)) to apply automatic formatting/linting/etc. when making a new commit:

```{code-block} console
$ prek install
```

It is a good idea to create a new branch when you start working on a new issue. Branches can be created [through GitHub](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/creating-and-deleting-branches-within-your-repository) or with the `git` command-line in the Terminal.

To keep up with changes in the Nipoppy repository while you work and avoid merge conflicts later on, make sure to:

- [Add the "upstream" Nipoppy repository as a remote](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/working-with-forks/fork-a-repo#configuring-git-to-sync-your-fork-with-the-upstream-repository) to your locally cloned repository
- [Keep your fork up to date](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/working-with-forks/syncing-a-fork#syncing-a-fork-branch-from-the-command-line) with the upstream repository

## Pull requests

All changes to the `main` branch of the code repository need to be done through GitHub [pull requests (PRs)](https://docs.github.com/en/pull-requests/collaborating-with-pull-requests/proposing-changes-to-your-work-with-pull-requests/creating-a-pull-request).

> [!WARNING]
> Before submitting a pull request, ensure that you are assigned to the corresponding issue. Pull requests will be closed if the issue is not assigned to the person opening the PR.

### Pull request title and linked issue

Once a pull request is marked ready for review (not a draft), the `Validate PR` check verifies the following requirements:

1. **Title prefix**: The PR title must start with one or more uppercase bracketed prefixes from the list below, followed by a space and an interpretable description (for example, `[ENH] Add new option` or `[BUG][DOC] Fix bug and update docs`). The allowed prefixes are based on the [NumPy Development Guide](https://numpy.org/doc/stable/dev/development_workflow.html#writing-the-commit-message) (with `[FIX]` as an alias for `[BUG]`) and correspond to the automatic labeling rules in `.github/labeler.yml`:

   | Prefix(es) | Label | Description |
   | --- | --- | --- |
   | `[BUG]`, `[FIX]` | `T.0 - Bug` | Bug fix |
   | `[ENH]` | `T.1 - Enhancement` | Enhancement or new feature |
   | `[MAINT]`, `[MNT]`, `[STY]`, `[TYP]` | `T.2 - Maintenance` | Maintenance (refactoring, style, typing, etc.) |
   | `[DOC]` | `T.3 - Documentation` | Documentation changes |
   | `[TST]` | `T.4 - Testing` | Adding or modifying tests |
   | `[DEP]` | `T.5 - Deprecation` | Deprecating or removing deprecated functionality |
   | `[REL]` | `T.6 - Release` | Release-related changes |

   `[WIP]` is not allowed for ready-for-review pull requests and must be removed or replaced with an allowed prefix before merging. Use a draft PR while work is still in progress.

2. **Linked closing issue**: The PR must link to at least one GitHub issue to close (for example, by including `Closes #<issue-number>` in the PR description). If you link an issue via the GitHub Development sidebar instead, edit the PR description to re-trigger the check or ask a maintainer to re-run it.

Automated bot PRs (such as Dependabot or `pre-commit.ci`) are exempt from these checks.

Nipoppy PR reviews may use the following emoji signifiers:

- 🧑‍🍳: Ready to merge or approved without suggestions
- 🍒: Some optional/suggested changes that could be nice to have but are not required to merge

If (required) changes are requested, please re-request a review from the reviewer once the comments have been addressed.

## Use of generative AI

The Nipoppy project follows this policy on AI-generated content to prevent maintenance burden and ensure that the codebase and documentation remain clean and maintainable.

Failure to abide by the following guidelines will result in the contribution being rejected.

- Declare AI use in the commit message or pull request description.
- Strictly follow the PR template without omitting any sections.
- Review all AI-generated content before requesting a review; i.e., do not blindly accept AI suggestions without understanding them.
- Take full responsibility for the contribution.

## Running the test suite locally

Whenever a pull request is created or updated, the entire test suite is run for all supported Python versions. The test suite can also be run locally by navigating to the root directory of the repo and running:

```{code-block} console
$ pytest
```

This will run the entire test suite, but it is also possible to only run a subset of tests. See the [pytest documentation](https://docs.pytest.org/en/latest/how-to/usage.html) for more information.

## Building the documentation

We use the [Sphinx framework](https://www.sphinx-doc.org/en/master/) for our documentation. To build the documentation locally, move into the `docs` directory:

```{code-block} console
$ cd docs
```

Then run:

```{code-block} console
$ make html
```

Then open the `build/html/index.html` file in a browser.

## Making a release

1. Visit the [Draft a new release](https://github.com/nipoppy/nipoppy/releases/new) page.
1. Create a new tag against `main` and use the "Generate release notes" feature.
    1. (Recommended) Add a summary to the release description.
1. Publish the release.
1. Make a post in the Discord server in the `#announcements` channel about the release and the summarized changes.

> [!NOTE]
> This will trigger the GitHub workflow for publishing the package to PyPI.

> [!WARNING]
> If you edit the release notes afterwards, make sure to rebuild the docs for that release to update the "What's new" section of the documentation.
