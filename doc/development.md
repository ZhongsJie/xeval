# Build and development commands

Trial commands from the repository root. Install uv and Python 3.11+ first.

## Development

```sh
make sync
make check
make format
```

`make sync` installs locked development dependencies. `make check` runs Ruff and
pytest. Formatting changes are explicit through `make format`.

## Python distributions

```sh
make build
```

The wheel and source distribution are written to `dist/`. `make build` and
`make executable` first install locked frontend dependencies with `npm ci` and
rebuild the report assets. Node.js 22+ and npm are required on the build machine;
the packaged application does not need Node.js. `make frontend` runs that step
independently. Direct `uv build` uses the existing static assets without rebuilding.

## Standalone executable

```sh
make executable
./dist/xeval --help
./dist/xeval validate examples/demo
./dist/xeval report --source results
```

PyInstaller builds a single executable for the current operating system and
architecture. Windows output is `dist/xeval.exe`; macOS and Linux use `dist/xeval`.
Build separately on each target platform. The executable bundles the Python
runtime and application dependencies. `xeval.toml`, tasks, results, and credentials
remain external; they are not embedded in the executable.

Use the same options as the Python CLI:

```sh
./dist/xeval run --task examples/demo --config xeval.toml --concurrency 2
```

`make clean` deletes only generated `build/` and `dist/` directories. It preserves
`xeval.toml` and evaluation results.

## Linux x86_64 executable

Docker Engine or Docker Desktop with Buildx is required. On an ARM host, the
Docker installation must support running `linux/amd64` containers.

```sh
make executable-linux-x86_64
file dist/linux-x86_64/xeval
```

The builder uses the base image's Debian repositories and retries APT downloads up to five times.

`make executable-linux` is an alias. The Linux binary is built and smoke-tested
inside a Linux amd64 container, then exported to `dist/linux-x86_64/xeval`.
This is a 64-bit x86 ELF executable, not a 32-bit i386 executable.
The Docker build compiles the frontend in a separate Node.js 22 stage using the
lockfile, then replaces the Python stage's static directory with those fresh assets.
Host `node_modules` directories are excluded from the build context.

The default image is `python:3.12-slim-bookworm` (glibc 2.36). Target machines need
compatible glibc; this binary does not target Alpine/musl. Build on an older
compatible distribution if older glibc support is required. The base can be
selected explicitly:

```sh
make executable-linux-x86_64 LINUX_PYTHON_IMAGE=python:3.12-slim-bookworm
```

The Docker context excludes credentials, results, Git data, environments, and
local build outputs. Only application sources, the dependency lock, and task
examples are copied into the build stages. No Agent service is contacted during
build verification.

## Pre-commit hooks

```sh
make hooks
make pre-commit
```

`make hooks` installs the Git hook. Each commit checks staged files with the
versions pinned in `.pre-commit-config.yaml`: Ruff lint/format, typos,
markdownlint-cli2, yamllint, and ShellCheck. Initial hook environment setup requires
network access. Node.js is required to initialize the Markdown hook environment.

`make pre-commit` checks all tracked files. Automatic fixes must be reviewed and
staged again; Ruff intentionally returns an error when applying fixes. New files
must be staged to participate in `--all-files` checks. Generated outputs, local
agent tooling, results, and environments are excluded. ShellCheck skips runs when
no applicable shell files are present.

## Python coding standard

Before adding, modifying, or reviewing Python, follow the repository
[Python coding standard](python-coding-standard.md), including docstring coverage
and the documented adaptations of the Google guide.

报告前端源码位于 `frontend/report/`，使用 React + TypeScript（strict）、TanStack Table core 与 esbuild。
英文/数字 Inter 字体随包提供，中文使用系统 sans fallback。编辑源码后执行：

```sh
cd frontend/report
npm ci --ignore-scripts
npm run typecheck
npm run build
npm test
npm run format:check
npm run check
```

`build` / `check` 均先执行 TypeScript 严格检查；CI 也执行同一命令。React 和状态模块使用 `.ts` / `.tsx`，API 类型及内容模块接口位于 `src/types.ts`；保存内容渲染辅助模块为 `src/saved-content.ts`，直接接受 TypeScript strict 检查。React 通过 `createRoot` 挂载，不使用 Preact alias。

`check` 将编译结果和随包文件逐字节比较，并拒绝静态目录中的额外文件；`build` 会清理这些旧文件，保留入口 index.html。
TypeScript 同时禁止未使用的局部声明和参数。生成的 dashboard.js、dashboard.css、字体和许可证
位于 `src/xeval/viewer/static`，与源码一起提交；运行报告只需要 Python，不需要 Node/CDN。
wheel 自动包含这些资源，单文件构建通过 --collect-data xeval 收集。
使用方式见 [报告前端](report-viewer.md)。

状态/API 与保存内容渲染的回归测试统一在 frontend/report 中运行，内容测试使用隔离的 document double：

```sh
npm --prefix frontend/report test
```

这是开发验证命令，运行报告前端仍不需要 Node。该测试不替代真实浏览器的视觉与交互验收。

## Continuous integration

GitHub Actions runs Ruff, pytest, frontend tests, Suite validation and an offline
fixture smoke evaluation. The smoke job uploads two independent batch summaries
and calls the reusable regression gate workflow. It acquires no real Agent or
model credentials. See [Suite and regression gates](regression-gates.md) for
local reproduction and for connecting explicitly generated business artifacts.
