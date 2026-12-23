// Copyright (c) 2014 Alexander Neumann and Restic contributors.
// Distributed under Restic's BSD-2-Clause license.
package main

import (
	"bufio"
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"regexp"
	"strings"

	"github.com/restic/restic/internal/data"
	"github.com/restic/restic/internal/global"
	"github.com/restic/restic/internal/restic"
	"github.com/restic/restic/internal/ui"
	"github.com/restic/restic/internal/walker"
	"github.com/spf13/cobra"
)

// One controller operation owns both pipes. A zero-length frame commits a
// response. EOF before that frame invalidates even a partially emitted listing.
type roomFrames struct{ out *bufio.Writer }

func (w roomFrames) Write(p []byte) (int, error) {
	if len(p) == 0 || len(p) > 16<<20 {
		return 0, fmt.Errorf("invalid room inspection frame size")
	}
	if err := binary.Write(w.out, binary.BigEndian, uint32(len(p))); err != nil {
		return 0, err
	}
	return w.out.Write(p)
}

func (w roomFrames) finish() error {
	if err := binary.Write(w.out, binary.BigEndian, uint32(0)); err != nil {
		return err
	}
	return w.out.Flush()
}

func newRoomInspectCommand(gopts *global.Options) *cobra.Command {
	return &cobra.Command{
		Use:    "room-inspect repository-id",
		Hidden: true,
		Args:   cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			return runRoomSession(cmd.Context(), *gopts, args[0], nil)
		},
	}
}

var roomTag = regexp.MustCompile("^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")

func runRoomSession(ctx context.Context, opts global.Options, expected string, binding *roomAppend) error {
	if !roomReadID.MatchString(expected) || opts.NoLock || opts.Term.InputIsTerminal() || opts.Term.OutputIsTerminal() {
		return fmt.Errorf("room inspection requires a bound repository and controller pipes")
	}
	printer := ui.NewProgressPrinter(true, 0, opts.Term)
	open := openWithReadLock
	if binding != nil {
		open = openWithAppendLock
	}
	ctx, repo, unlock, err := open(ctx, opts, false, printer)
	if err != nil {
		return err
	}
	defer unlock()
	if config := repo.Config(); config.ID != expected || config.Version != 2 {
		return fmt.Errorf("room inspection repository binding mismatch")
	}
	frames := roomFrames{bufio.NewWriterSize(opts.Term.OutputRaw(), 64<<10)}
	enc := json.NewEncoder(frames)
	listing := jsonLsPrinter{enc: enc}
	commands := bufio.NewScanner(opts.Term.InputRaw())
	commands.Buffer(make([]byte, 256), 256)
	indexed := false
	loadIndex := func() error {
		if !indexed {
			if err := repo.LoadIndex(ctx, printer); err != nil {
				return err
			}
			indexed = true
		}
		return nil
	}
	for commands.Scan() {
		if err := ctx.Err(); err != nil {
			return err
		}
		op, arg, _ := strings.Cut(commands.Text(), " ")
		switch op {
		case "backup":
			if binding == nil {
				return fmt.Errorf("no verified child capture session")
			}
			err = binding.capture(ctx, opts, repo, frames, arg)
			indexed = false
		case "config":
			if arg != "" {
				return fmt.Errorf("invalid config request")
			}
			err = enc.Encode(repo.Config())
		case "list":
			if arg != "" && !roomTag.MatchString(arg) {
				return fmt.Errorf("invalid snapshot tag")
			}
			err = data.ForAllSnapshots(ctx, repo, repo, nil, func(_ restic.ID, sn *data.Snapshot, loadErr error) error {
				if loadErr != nil {
					return loadErr
				}
				if arg != "" && !sn.HasTags([]string{arg}) {
					return nil
				}
				return listing.Snapshot(sn)
			})
		case "snapshot", "ls", "tree", "data":
			if !roomReadID.MatchString(arg) {
				return fmt.Errorf("room inspection requires an exact identifier")
			}
			id, parseErr := restic.ParseID(arg)
			if parseErr != nil {
				return parseErr
			}
			if op == "snapshot" || op == "ls" {
				sn, loadErr := data.LoadSnapshot(ctx, repo, id)
				if loadErr != nil {
					return loadErr
				}
				if sn.Tree == nil {
					return fmt.Errorf("missing snapshot tree")
				}
				if binding != nil && binding.parent == arg {
					binding.parentChecked = true
				}
				// A backup may have added packs since the last snapshot.
				indexed = false
				if err = listing.Snapshot(sn); err != nil {
					return err
				}
				if op == "ls" {
					if err := loadIndex(); err != nil {
						return err
					}
					err = walker.Walk(ctx, repo, *sn.Tree, walker.WalkVisitor{
						ProcessNode: func(_ restic.ID, name string, node *data.Node, walkErr error) error {
							if walkErr != nil || node == nil {
								return walkErr
							}
							return listing.Node(name, node, false)
						},
					})
				}
			} else {
				if err := loadIndex(); err != nil {
					return err
				}
				kind := restic.TreeBlob
				if op == "data" {
					kind = restic.DataBlob
				}
				size, ok := repo.LookupBlobSize(kind, id)
				if !ok || size == 0 || size > 16<<20 {
					return fmt.Errorf("invalid room inspection blob size")
				}
				blob, readErr := repo.LoadBlob(ctx, kind, id, nil)
				if readErr != nil {
					return readErr
				}
				if uint(len(blob)) != size || restic.Hash(blob) != id {
					return fmt.Errorf("invalid room inspection blob")
				}
				_, err = frames.Write(blob)
			}
		default:
			return fmt.Errorf("unsupported room inspection request")
		}
		if err != nil {
			return err
		}
		if err := frames.finish(); err != nil {
			return err
		}
	}
	return commands.Err()
}
