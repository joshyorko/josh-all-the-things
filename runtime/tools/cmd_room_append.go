// Copyright (c) 2014 Alexander Neumann and Restic contributors.
// Distributed under Restic's BSD-2-Clause license.
package main

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"sync"

	"github.com/restic/restic/internal/global"
	"github.com/restic/restic/internal/repository"
	"github.com/restic/restic/internal/ui"
	"github.com/spf13/cobra"
	"github.com/spf13/pflag"
)

var roomCaptureTag = regexp.MustCompile("^composition:jat-[0-9a-f]{32}$")
var roomExclusions = regexp.MustCompile("^excludes-[0-9a-f]{32}$")

// The ordinary backup command still opens and locks its own repository.
func runBackup(ctx context.Context, opts BackupOptions, gopts global.Options, term ui.Terminal, args []string) error {
	return runBackupOnRepository(ctx, opts, gopts, term, args, nil)
}

type roomAppend struct {
	parent, tag, private string
	parentChecked, used  bool
}

func newRoomAppendCommand(gopts *global.Options) *cobra.Command {
	return &cobra.Command{
		Use:    "room-append repository-id parent-id capture-tag private-dir",
		Hidden: true,
		Args:   cobra.ExactArgs(4),
		RunE: func(cmd *cobra.Command, args []string) error {
			if runtime.GOOS != "linux" || !roomReadID.MatchString(args[1]) || !roomCaptureTag.MatchString(args[2]) || !filepath.IsAbs(args[3]) {
				return fmt.Errorf("invalid child capture binding")
			}
			dir, err := os.Lstat(args[3])
			if err != nil || !dir.IsDir() || dir.Mode().Perm()&0077 != 0 {
				return fmt.Errorf("capture requires a private directory")
			}
			binding := &roomAppend{parent: args[1], tag: args[2], private: args[3]}
			return runRoomSession(cmd.Context(), *gopts, args[0], binding)
		},
	}
}

// Forward the native backup command's JSON events on the same bounded stream.
type roomEvents struct {
	ui.Terminal
	frames  roomFrames
	mu      sync.Mutex
	failure error
	cancel  context.CancelFunc
}

func (out *roomEvents) Print(line string) {
	out.mu.Lock()
	defer out.mu.Unlock()
	if out.failure == nil {
		_, out.failure = out.frames.Write([]byte(line))
		if out.failure == nil {
			out.failure = out.frames.out.Flush()
		}
		if out.failure != nil {
			out.cancel()
		}
	}
}

func (b *roomAppend) capture(ctx context.Context, gopts global.Options, repo *repository.Repository, frames roomFrames, name string) error {
	if !b.parentChecked || b.used || !roomExclusions.MatchString(name) {
		return fmt.Errorf("unexpected child capture request")
	}
	b.used = true
	exclude := filepath.Join(b.private, name)
	info, err := os.Lstat(exclude)
	if err != nil || !info.Mode().IsRegular() {
		return fmt.Errorf("missing capture exclusions")
	}
	host, err := os.Hostname()
	if err != nil {
		return err
	}
	var opts BackupOptions
	opts.AddFlags(pflag.NewFlagSet("backup", pflag.ContinueOnError))
	opts.NoScan, opts.Parent, opts.Host = true, b.parent, host
	opts.ExcludeFiles = []string{exclude}
	if err := opts.Tags.Set(b.tag); err != nil {
		return err
	}
	gopts.JSON = true
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	events := &roomEvents{Terminal: gopts.Term, frames: frames, cancel: cancel}
	gopts.Term = events
	if err := runBackupOnRepository(ctx, opts, gopts, events, []string{"."}, repo); err != nil {
		return err
	}
	events.mu.Lock()
	defer events.mu.Unlock()
	return events.failure
}
