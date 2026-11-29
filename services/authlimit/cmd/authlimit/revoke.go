package main

import (
	"context"
	"flag"
	"fmt"
	"os"
	"time"

	"authlimit/internal/config"
	"authlimit/internal/revoke"
)

// openRevocations connects to the same Redis the replicas poll, so an operator command works from any replica's container; it needs the
// replica's environment (the Redis address and the key prefix), which `docker compose exec` already has.
func openRevocations() (l *revoke.List, cfg config.Config, done func(), err error) {
	cfg, err = config.Load(os.Getenv)
	if err != nil {
		return nil, cfg, nil, fmt.Errorf("configuration:\n%w", err)
	}
	rdb, err := redisClient(cfg)
	if err != nil {
		return nil, cfg, nil, err
	}
	timeout := cfg.RedisTimeout
	if timeout < 2*time.Second {
		timeout = 2 * time.Second // an operator command may wait a little longer than a request may
	}
	l = revoke.New(rdb, revoke.Config{
		Prefix: cfg.KeyPrefix, PollEvery: cfg.RevocationPoll, MaxStale: cfg.RevocationMaxStaleness,
		Policy: revoke.Policy(cfg.RevocationUnavailable), Timeout: timeout,
	}, nil, nil, nil)
	return l, cfg, func() { _ = rdb.Close() }, nil
}

// blockCmd implements `authlimit block` and `authlimit unblock`.
func blockCmd(name string, args []string) int {
	fs := flag.NewFlagSet(name, flag.ContinueOnError)
	tenant := fs.String("tenant", "", "the person's tenant, as the logs name it (a platform's is <platform>~<tenant>)")
	sub := fs.String("sub", "", "the person's id, as the logs name it (a platform's is <platform>~<user>)")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	if *tenant == "" || *sub == "" {
		return fail("%s: --tenant and --sub are both required", name)
	}
	l, cfg, done, err := openRevocations()
	if err != nil {
		return fail("%v", err)
	}
	defer done()
	within := cfg.RevocationPoll + time.Second
	if name == "block" {
		if err := l.Block(context.Background(), *tenant, *sub); err != nil {
			return fail("%v", err)
		}
		fmt.Printf("blocked %s/%s: refused on every replica within %s, until `authlimit unblock`\n", *tenant, *sub, within)
		return 0
	}
	was, err := l.Unblock(context.Background(), *tenant, *sub, time.Now())
	if err != nil {
		return fail("%v", err)
	}
	if !was {
		return fail("unblock: %s/%s is not blocked", *tenant, *sub)
	}
	fmt.Printf("unblocked %s/%s: a token issued from the next second works within %s\n", *tenant, *sub, within)
	return 0
}

// revokeCmd implements `authlimit revoke`.
func revokeCmd(args []string) int {
	fs := flag.NewFlagSet("revoke", flag.ContinueOnError)
	tenant := fs.String("tenant", "", "the person's tenant (the token's organization)")
	sub := fs.String("sub", "", "the person's id (the token's subject)")
	list := fs.Bool("list", false, "show the current revocations and blocks instead of adding one")
	if err := fs.Parse(args); err != nil {
		return 2
	}
	l, cfg, done, err := openRevocations()
	if err != nil {
		return fail("%v", err)
	}
	defer done()
	ctx := context.Background()

	if *list {
		entries, err := l.Entries(ctx)
		if err != nil {
			return fail("revoke --list: %v", err)
		}
		if len(entries) == 0 {
			fmt.Println("no revocations")
		}
		for _, e := range entries {
			if e.Blocked {
				fmt.Printf("%s/%s  blocked until `authlimit unblock`\n", e.Tenant, e.Principal)
				continue
			}
			fmt.Printf("%s/%s  tokens issued up to %s are void\n", e.Tenant, e.Principal, e.At.UTC().Format(time.RFC3339))
		}
		return 0
	}
	if *tenant == "" || *sub == "" {
		return fail("revoke: --tenant and --sub are both required")
	}
	now := time.Now()
	if err := l.Add(ctx, *tenant, *sub, now, cfg.MaxTokenLifetime); err != nil {
		return fail("%v", err)
	}
	fmt.Printf("revoked %s/%s: every token issued to them up to %s is void on every replica within %s; a new sign-in works from the next second\n",
		*tenant, *sub, now.UTC().Format(time.RFC3339), cfg.RevocationPoll+time.Second)
	return 0
}
