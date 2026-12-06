# Şerit

Şerit adds a Windows desktop bar with shortcuts to your apps, clipboard history, and usage information for supported AI tools. The optional top strip shows the clock and system controls. The lower bar makes remaining Claude and Codex quota visible alongside the apps you use.

![Close-up of the lower bar with sample quota values](docs/quota-preview.png)

The preview uses sample values. Live quota depends on the supported tools and accounts available on your machine.

## Grok Build quota

Install the [Grok Build terminal app](https://docs.grok.com/build/agents-window/help/getting-started/install) for Windows, sign in there, and enable **Grok** under Şerit’s card settings. Şerit reads the plan’s included usage and reset time through the installed `grok` command. When Grok reports a reset time without a usage percentage, Şerit keeps the reset time visible and leaves the percentage blank. Hermes session totals are shown separately when available.

## Run from source

Use Windows and Python 3.12. Run these commands in PowerShell from the extracted source folder.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\pythonw.exe .\serit_v5.pyw
```

The Windows taskbar stays visible by default. You can change that in Şerit settings.

## Run the tests

From the same PowerShell window, set Qt to render without opening desktop windows and run the test suite.

```powershell
.\.venv\Scripts\python.exe -m pip install pytest
$env:QT_QPA_PLATFORM = 'offscreen'
$env:SERIT_TEST = '1'
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider tests
```

When reporting a bug, include the Windows version, display scaling if it affects the layout, and steps to reproduce it. Use example data in screenshots and logs.

## Exit or remove Şerit

Choose **Kapat** from Şerit’s menu. If you enabled taskbar hiding and Windows does not restore the taskbar, run `gorev-cubugu-geri.cmd` from the same folder before removing it. Exit Şerit before deleting the extracted folder.

## License

Şerit is released under the [Apache License 2.0](LICENSE).
