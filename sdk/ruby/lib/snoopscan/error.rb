# frozen_string_literal: true

module SnoopScan
  # An error returned by the API, or raised by the client when the API could
  # not be reached.
  #
  # Carries the machine-readable code so callers can branch on it: BLOCKED
  # and TARGET_ERROR mean different things and deserve different handling.
  #
  # +message+ (and +to_s+) read "CODE: message"; +api_message+ is the bare
  # message as the API sent it.
  class Error < StandardError
    attr_reader :code, :api_message, :detail, :status, :retry_after

    def initialize(code, message, detail = nil, status: nil, retry_after: nil)
      @code = code.to_s
      @api_message = message.to_s
      @detail = detail.is_a?(Hash) ? detail : {}
      @status = status
      @retry_after = retry_after
      super("#{@code}: #{@api_message}")
    end

    # The target refused us. Retrying as-is will not help.
    def blocked?
      code == "BLOCKED"
    end

    # The site responded, but not with the page: a genuine 404 or 5xx, not
    # us being blocked. Retrying will not help.
    def target_error?
      code == "TARGET_ERROR"
    end

    def rate_limited?
      code == "RATE_LIMITED"
    end
  end
end
