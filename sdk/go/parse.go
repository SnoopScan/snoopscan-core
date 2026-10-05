package snoopscan

import (
	"bytes"
	"context"
	"mime/multipart"
	"net/http"
	"os"
	"path/filepath"
	"strings"
)

// ParseInput is the input to [Client.Parse]. Set exactly one of URL, Path or
// Content.
type ParseInput struct {
	// URL is a document on the web. The engine fetches it and reads PDFs,
	// HTML and text. A Word document (.docx) must be uploaded instead.
	URL string
	// Path is a file on disk, uploaded as it is (binary-safe).
	Path string
	// Content is a document already in memory. For text, pass
	// []byte(text) and a Filename such as "notes.txt".
	Content []byte
	// Filename names the upload and says what kind of document it is.
	// Defaults to the base name of Path, or "document" for Content.
	Filename string
}

// Parse turns a document into markdown: PDF, DOCX, HTML, TXT or Markdown.
// It returns {markdown, url, kind, metadata, cost}.
//
// A file (Path or Content) is uploaded as multipart to POST /v1/parse. A URL
// is read through POST /v1/scrape with the PDF parser, and the answer is
// reshaped to match an upload, so callers need not care which ran.
func (c *Client) Parse(ctx context.Context, in ParseInput) (map[string]any, error) {
	given := 0
	if in.URL != "" {
		given++
	}
	if in.Path != "" {
		given++
	}
	if in.Content != nil {
		given++
	}
	if given != 1 {
		return nil, newError(CodeInvalidRequest, "parse takes exactly one of url, path or content", nil)
	}

	if in.URL != "" {
		return c.parseURL(ctx, in.URL)
	}

	name, content := in.Filename, in.Content
	if in.Path != "" {
		data, err := os.ReadFile(in.Path)
		if err != nil {
			e := invalidRequest("could not read %s: %v", in.Path, err)
			e.cause = err
			return nil, e
		}
		content = data
		if name == "" {
			name = filepath.Base(in.Path)
		}
	}
	if name == "" {
		name = "document"
	}

	var buf bytes.Buffer
	form := multipart.NewWriter(&buf)
	part, err := form.CreateFormFile("file", name)
	if err == nil {
		_, err = part.Write(content)
	}
	if err == nil {
		err = form.Close()
	}
	if err != nil {
		e := invalidRequest("could not build the upload: %v", err)
		e.cause = err
		return nil, e
	}

	data, err := c.do(ctx, &request{
		method: http.MethodPost,
		path:   "/v1/parse",
		body:   buf.Bytes(),
		// The writer's own content type carries the boundary; a JSON
		// content type here would hide the file from the server.
		contentType: form.FormDataContentType(),
		timeout:     c.timeout,
		safe:        true,
	})
	if err != nil {
		return nil, err
	}
	return asMap(data), nil
}

func (c *Client) parseURL(ctx context.Context, docURL string) (map[string]any, error) {
	pathPart, _, _ := strings.Cut(strings.ToLower(docURL), "?")
	if strings.HasSuffix(pathPart, ".docx") {
		return nil, newError(CodeInvalidRequest,
			"A Word document is read from a file, not a URL: download it and pass a path.", nil)
	}
	body := map[string]any{"url": docURL, "formats": []string{"markdown"}, "parsers": []string{"pdf"}}
	raw, err := c.postJSON(ctx, "/v1/scrape", body, true)
	if err != nil {
		return nil, err
	}
	data := asMap(raw)
	meta := asMap(data["metadata"])
	source := asString(meta["sourceURL"])
	if source == "" {
		source = asString(meta["url"])
	}
	if source == "" {
		source = docURL
	}
	return map[string]any{
		"markdown": asString(data["markdown"]),
		"url":      source,
		"kind":     "url",
		"metadata": meta,
		"cost":     data["cost"],
	}, nil
}
