package auth

import (
	"sync"
	"time"
)

type rateRule struct {
	key   string
	limit int
}

type rateBucket struct {
	count int
	reset time.Time
}

// rateLimiter is a fixed-window in-memory limiter.
// shortcut: per-process counters; move to Postgres/Redis before running multiple API replicas.
type rateLimiter struct {
	mu      sync.Mutex
	window  time.Duration
	buckets map[string]*rateBucket
}

func newRateLimiter(window time.Duration) *rateLimiter {
	if window <= 0 {
		window = 15 * time.Minute
	}
	return &rateLimiter{window: window, buckets: make(map[string]*rateBucket)}
}

// AllowAll checks every rule first and only then increments counters, so a
// blocked rule never consumes another rule's quota.
func (l *rateLimiter) AllowAll(now time.Time, rules ...rateRule) bool {
	l.mu.Lock()
	defer l.mu.Unlock()

	for key, b := range l.buckets {
		if !b.reset.After(now) {
			delete(l.buckets, key)
		}
	}
	for _, r := range rules {
		if r.limit <= 0 || r.key == "" {
			continue
		}
		if b, ok := l.buckets[r.key]; ok && b.count >= r.limit && b.reset.After(now) {
			return false
		}
	}
	for _, r := range rules {
		if r.limit <= 0 || r.key == "" {
			continue
		}
		b, ok := l.buckets[r.key]
		if !ok || !b.reset.After(now) {
			b = &rateBucket{reset: now.Add(l.window)}
			l.buckets[r.key] = b
		}
		b.count++
	}
	return true
}
