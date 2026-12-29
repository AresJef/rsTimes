from typing import SupportsFloat
from rstimes import parse, Delta, Pydt, Pddt, parse_str, parse_to_epoch
Delta(unknown=1)  # expect-error reportCallIssue
Pydt(2024, 1, 1).day_of_year()  # expect-error reportCallIssue
_ = Pydt(2024, 1, 1).weekday + 1  # expect-error reportOperatorIssue
Pydt(2024, 1, 1).__add__(o=Delta(days=1))  # expect-error reportCallIssue,reportCallIssue
Pddt(['2024-01-01'], as_unit='us')  # expect-error reportCallIssue
Pddt(['2024-01-01']).round(unit='s')  # expect-error reportCallIssue
Pddt(['2024-01-01']).as_unit(as_unit='us')  # expect-error reportCallIssue,reportCallIssue
Pddt(['2024-01-01']).pddt.replace(day='1')  # expect-error reportArgumentType
Pddt(['2024-01-01']).snap(freq='15min')  # expect-error reportCallIssue
Pddt(['2024-01-01']).fsp([1, 2])  # expect-error reportArgumentType
parse_str('2024-01-01', unknown=True)  # expect-error reportCallIssue
parse_to_epoch('2024-01-01', unknown=True)  # expect-error reportCallIssue

Pydt(2024, 1, 1).to_date(month="February")  # expect-error reportArgumentType
Pydt(2024, 1, 1).to_datetime(month="February")  # expect-error reportArgumentType


def rejected_inputs(number: SupportsFloat, factory: type[Pydt] | None) -> None:
    parse_to_epoch(0, input_unit="minute")  # expect-error reportArgumentType
    Pydt.fromseconds(number)  # expect-error reportArgumentType
    Pydt(2024, 1, 1).diff("2024-01-01", "ns")  # expect-error reportArgumentType
    Pydt(2024, 1, 1).diff(None, "D")  # expect-error reportArgumentType
    parse("2024-01-01", dtclass=factory).to_next_month()  # expect-error reportAttributeAccessIssue
    parse_str("2024-01-01", dtclass=factory).to_next_month()  # expect-error reportAttributeAccessIssue
