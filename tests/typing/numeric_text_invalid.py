from rstimes.parser import parse_to_float, parse_to_integer

parse_to_integer(b"12")  # expect-error reportArgumentType
parse_to_integer("12", strict=1)  # expect-error reportArgumentType
parse_to_float("12", allow_grouping="yes")  # expect-error reportArgumentType
parse_to_float("12", False)  # expect-error reportCallIssue
parse_to_integer("12", comma_decimal=True)  # expect-error reportCallIssue
parse_to_float("12", comma_decimal=True)  # expect-error reportCallIssue
