# Project Tracker

A web app for running projects with shared staff. Admins create projects and users, managers staff their projects and split them into
milestones and goals, and employees log the hours they spend.

**[Try the live demo](https://project-tracker-live.vercel.app)** with one-click sign-in as an Admin, Manager or Employee. The people and
projects are made up, and the data starts over every day.

- **Admins** see the health of every project, manage users, archive projects and read the audit log.
- **Managers** assign people, set milestones and goals, and compare work done with time and money spent.
- **Employees** see their project, milestone and goals, and log time.

## How it works

- **Built with** React, Vite and Material UI, a Python API, and PostgreSQL.
- **Permissions** are checked on the server for every request. The website only hides what a role cannot do.
- **Staffing rules** are enforced by the database: a person has at most one active project, and one open milestone in it, even when two
  managers assign them at the same moment.
- **Audit log:** every change is recorded with who made it, and nobody can edit the record.
- **Hosting:** the demo runs on Vercel with a Neon database. It was first built for AWS (Lambda, S3, CloudFront and Aurora).

[PROJECT_TRACKER.md](./PROJECT_TRACKER.md) covers the code layout, running it locally, tests, hosting, trade-offs and known gaps.

## Credits

Built on the starter code from [Citi's coding workshop](https://github.com/citi/coding-workshop-participant). The starter's scripts,
infrastructure and [workshop guide](./docs/README.md) are the work of its authors: [@heilmancs](https://github.com/heilmancs),
[@eistrati](https://github.com/eistrati), [@corneliusmith](https://github.com/corneliusmith),
[@jparevalo27](https://github.com/jparevalo27) and [@michael-annucci](https://github.com/michael-annucci).

See [LICENSE](./LICENSE) for the license.
