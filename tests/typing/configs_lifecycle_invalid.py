from rstimes import Configs

Configs.__new__(Configs, yearfirst=1)  # expect-error reportArgumentType
Configs.__new__(Configs, dayfirst=None)  # expect-error reportArgumentType
Configs.__new__(Configs, unknown=True)  # expect-error reportCallIssue
