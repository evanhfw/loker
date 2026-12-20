package main

import (
	"context"
	"errors"

	"github.com/jackc/pgx/v5"

	"github.com/evanhfw/loker/go/internal/core"
)

type coreJobResolver struct {
	store publicJobStore
}

// JobKeyBySlug maps a public job slug to its job_key for close reports.
func (r coreJobResolver) JobKeyBySlug(ctx context.Context, slug string) (int64, error) {
	job, err := r.store.Get(ctx, slug)
	if errors.Is(err, pgx.ErrNoRows) {
		return 0, core.ErrJobNotFound
	}
	if err != nil {
		return 0, err
	}
	return job.JobKey, nil
}
