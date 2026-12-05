# Repository delivery

The initial Fios stack is on `main` because GitHub had no base branch when this
repository was created. The customized LiteLLM dashboard is pinned as the
`litellm-source` submodule at the `mcteer/litellm` `fios-media-ui` branch commit
`459cdb376d069f80ab3ec4196109e8e04e6ce284`.

The stack intentionally does not commit `.env.local`, credentials, dependency
folders, generated frontend output, caches, or local media. See `README.md` for
setup and deployment instructions.
