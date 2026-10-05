package snoopscan

import (
	"context"
	"net/url"
	"strconv"
)

// CreateMonitor watches pages for changes on a schedule: POST /v1/monitor.
// It always sends the pages as "urls", a list, even for one page. Options:
// "intervalMinutes" (5 or more, default 60), "goal", "webhook". Never
// retried after a 5xx, since a repeat could create a duplicate monitor.
func (c *Client) CreateMonitor(ctx context.Context, name string, urls []string, opts Options) (map[string]any, error) {
	body := merge(map[string]any{"name": name}, opts)
	body["urls"] = nonNil(urls)
	data, err := c.postJSON(ctx, "/v1/monitor", body, false)
	if err != nil {
		return nil, err
	}
	return asMap(data), nil
}

// Monitors lists your monitors: GET /v1/monitor.
func (c *Client) Monitors(ctx context.Context) ([]map[string]any, error) {
	data, err := c.get(ctx, "/v1/monitor", nil)
	if err != nil {
		return nil, err
	}
	return asMaps(asMap(data)["monitors"]), nil
}

// Monitor returns one monitor: GET /v1/monitor/{id}.
func (c *Client) Monitor(ctx context.Context, id string) (map[string]any, error) {
	seg, err := segment("monitor", id)
	if err != nil {
		return nil, err
	}
	data, err := c.get(ctx, "/v1/monitor/"+seg, nil)
	if err != nil {
		return nil, err
	}
	return asMap(data), nil
}

// DeleteMonitor deletes a monitor: DELETE /v1/monitor/{id}.
func (c *Client) DeleteMonitor(ctx context.Context, id string) error {
	seg, err := segment("monitor", id)
	if err != nil {
		return err
	}
	_, err = c.del(ctx, "/v1/monitor/"+seg)
	return err
}

// RunMonitor runs a check now and returns it: POST /v1/monitor/{id}/run.
// Each page in a check is same, changed (with a diff), new or error.
func (c *Client) RunMonitor(ctx context.Context, id string) (map[string]any, error) {
	seg, err := segment("monitor", id)
	if err != nil {
		return nil, err
	}
	data, err := c.postJSON(ctx, "/v1/monitor/"+seg+"/run", map[string]any{}, false)
	if err != nil {
		return nil, err
	}
	return asMap(data), nil
}

// MonitorChecks returns a monitor's recent checks, newest first:
// GET /v1/monitor/{id}/checks. limit <= 0 means 20.
func (c *Client) MonitorChecks(ctx context.Context, id string, limit int) ([]map[string]any, error) {
	seg, err := segment("monitor", id)
	if err != nil {
		return nil, err
	}
	if limit <= 0 {
		limit = 20
	}
	data, err := c.get(ctx, "/v1/monitor/"+seg+"/checks", url.Values{"limit": {strconv.Itoa(limit)}})
	if err != nil {
		return nil, err
	}
	return asMaps(asMap(data)["checks"]), nil
}
