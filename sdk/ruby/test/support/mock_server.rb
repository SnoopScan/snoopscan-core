# frozen_string_literal: true

require "json"
require "socket"

# A tiny HTTP/1.1 server on 127.0.0.1 for the tests. It records every
# request and answers from a queue of canned responses, one per request.
# No network beyond the loopback interface, no extra gems.
class MockServer
  Request = Struct.new(:method, :path, :query, :headers, :body) do
    def json
      JSON.parse(body)
    end

    def header(name)
      headers[name.downcase]
    end
  end

  Response = Struct.new(:status, :headers, :body, :delay)

  REASONS = {
    200 => "OK", 400 => "Bad Request", 404 => "Not Found", 429 => "Too Many Requests",
    500 => "Internal Server Error", 502 => "Bad Gateway", 503 => "Service Unavailable",
    504 => "Gateway Timeout"
  }.freeze

  attr_reader :requests

  def initialize
    @server = TCPServer.new("127.0.0.1", 0)
    @requests = []
    @responses = []
    @lock = Mutex.new
    @thread = Thread.new { serve }
    @thread.report_on_exception = false
  end

  def port
    @server.addr[1]
  end

  def url
    "http://127.0.0.1:#{port}"
  end

  # Queue a response. A Hash or Array body is sent as JSON.
  def enqueue(status: 200, body: nil, headers: {}, delay: 0)
    text = body.is_a?(String) ? body : JSON.generate(body)
    @lock.synchronize { @responses << Response.new(status, headers, text, delay) }
    self
  end

  def ok(data)
    enqueue(body: { "success" => true, "data" => data })
  end

  def fail_with(status, code, message, detail = nil, headers: {})
    error = { "code" => code, "message" => message }
    error["detail"] = detail if detail
    enqueue(status: status, body: { "success" => false, "error" => error }, headers: headers)
  end

  def stop
    @thread.kill
    @server.close
  rescue IOError
    nil
  end

  private

  def serve
    loop do
      socket = @server.accept
      Thread.new(socket) { |s| handle(s) }
    end
  end

  def handle(socket)
    request_line = socket.gets
    return unless request_line

    method, target, = request_line.split(" ", 3)
    headers = {}
    while (line = socket.gets) && line != "\r\n"
      name, value = line.split(":", 2)
      headers[name.strip.downcase] = value.to_s.strip
    end
    length = headers.fetch("content-length", "0").to_i
    body = length.positive? ? socket.read(length) : ""
    path, query = target.split("?", 2)

    response = @lock.synchronize do
      @requests << Request.new(method, path, query, headers, body)
      @responses.shift
    end
    response ||= Response.new(500, {}, "no canned response queued", 0)
    sleep(response.delay) if response.delay.positive?
    write(socket, response)
  rescue IOError, SystemCallError
    nil
  ensure
    socket.close unless socket.closed?
  end

  def write(socket, response)
    lines = ["HTTP/1.1 #{response.status} #{REASONS.fetch(response.status, 'Status')}"]
    headers = { "Content-Type" => "application/json", "Content-Length" => response.body.bytesize.to_s,
                "Connection" => "close" }.merge(response.headers)
    headers.each { |k, v| lines << "#{k}: #{v}" }
    socket.write("#{lines.join("\r\n")}\r\n\r\n#{response.body}")
  end
end
