<img src="https://gitpro.dev/icon.png" alt="llmpro" width="72" height="72">

# llmpro for VS Code

This is the [gitpro extension](https://marketplace.visualstudio.com/items?itemName=yantrakar.gitpro)
under the llmpro name: the same code and version. Install one of the two, not both, since they add the
same commands and views.

llmpro ships in the [gitpro](https://gitpro.dev) package and has its version. It keeps the chats,
memories, instruction files and skills of your AI assistants in one plain-text git repo, and checks that
no secret leaks out of it. The extension shows in the status bar which git identity and SSH key the
current repo commits with, turns red when it is the wrong one, and offers the fix.

It needs the gitpro CLI, which installing llmpro also gives you:

```sh
pipx install llmpro        # or: pipx install gitpro
```

Set `gitpro.path` if `gitpro` is not on `PATH`. The settings and commands are gitpro's; see the
[gitpro extension's page](https://marketplace.visualstudio.com/items?itemName=yantrakar.gitpro) for
what each one does, and [llmpro's README](https://github.com/sandeepshelke/gitpro/blob/main/llmpro/README.md)
for the store.
