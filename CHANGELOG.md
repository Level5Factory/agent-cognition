# Changelog

Before 1.0 a minor version may change the interface, so pin the minor version.

## 0.1.2

- `agent-cognition bench` lets agents try tasks with a known answer, and counts what each one solves, costs and takes. Any agent that starts from a command line can be tried.
- `agent-cognition measure` counts a check that failed also if it passed when it was run again on the same commit. It sees reverts among the commits of a merge, leaves out those of other repositories, and no longer depends on two more settings of Git. If GitHub lists more than it can read, it says so.
- On Windows with Python 3.11, a check finds a program that is named by its path without its ending.

## 0.1.1

- `agent-cognition measure` counts review rounds, repeated failures, comments by people, reverts and later fixes for the last merged pull requests on GitHub. It can compare those that carry a label with the others.

## 0.1.0

The first release. It needs no model.

- `agent-cognition check` runs the tests, compilers and schemas that `cognition.toml` names, and answers pass, fail or not checked.
- The event log, which is only ever added to, and the formats of its events and of the check report as JSON Schema.
