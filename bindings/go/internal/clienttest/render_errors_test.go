// SPDX-FileCopyrightText: Copyright (c) 2024-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
// SPDX-License-Identifier: Apache-2.0

package clienttest

import (
	"encoding/json"
	"reflect"
	"testing"

	"github.com/dsx-ai-factory/nv-config-manager/bindings/go/render"
)

func TestRenderErrorResponsePreservesDetailShapes(t *testing.T) {
	for _, payload := range []string{
		`{"detail":"Failed to render device device-1: Missing device.services.ztp"}`,
		`{"detail":[{"type":"string_type","loc":["body","commit_message"],"msg":"Input should be a valid string"}]}`,
	} {
		t.Run(payload, func(t *testing.T) {
			var response render.RenderErrorResponse
			if err := json.Unmarshal([]byte(payload), &response); err != nil {
				t.Fatalf("decode render error: %v", err)
			}
			encoded, err := json.Marshal(response)
			if err != nil {
				t.Fatalf("encode render error: %v", err)
			}
			var want, got interface{}
			if err := json.Unmarshal([]byte(payload), &want); err != nil {
				t.Fatal(err)
			}
			if err := json.Unmarshal(encoded, &got); err != nil {
				t.Fatal(err)
			}
			if !reflect.DeepEqual(want, got) {
				t.Fatalf("render error detail changed: got %s, want %s", encoded, payload)
			}
		})
	}
}
