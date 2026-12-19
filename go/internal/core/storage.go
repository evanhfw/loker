package core

import "context"

// CVStorage stores raw CV bytes in private object storage. Implementations
// never log keys or bytes and must fail closed when unconfigured.
type CVStorage interface {
	Put(ctx context.Context, key string, data []byte, contentType string) error
	Delete(ctx context.Context, key string) error
}
