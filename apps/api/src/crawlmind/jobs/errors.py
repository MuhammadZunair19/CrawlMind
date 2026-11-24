"""Safe domain errors mapped at the API boundary."""


class JobError(Exception):
    code = "job_error"


class ResourceNotFoundError(JobError):
    code = "not_found"


class ResourceConflictError(JobError):
    code = "conflict"


class JobConfigurationError(JobError):
    code = "invalid_job_configuration"
