class DuplicateEmailError(Exception):
    pass


class InvalidCredentialsError(Exception):
    pass


class InvalidTokenError(Exception):
    pass


class AuthenticationRequiredError(Exception):
    pass


class InvalidAccessTokenError(Exception):
    pass
