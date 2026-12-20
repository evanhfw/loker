package storage

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"net/url"
	"sort"
	"strconv"
	"strings"
	"time"
)

const emptySHA256 = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"

type sigV4Input struct {
	method      string
	rawURL      string
	accessKey   string
	secretKey   string
	region      string
	service     string
	payloadHash string
	now         time.Time
	headers     map[string]string
	presign     bool
	expires     int
}

func hmacSHA256(key []byte, message string) []byte {
	mac := hmac.New(sha256.New, key)
	_, _ = mac.Write([]byte(message))
	return mac.Sum(nil)
}

func signingKey(secret, dateStamp, region, service string) []byte {
	key := hmacSHA256([]byte("AWS4"+secret), dateStamp)
	key = hmacSHA256(key, region)
	key = hmacSHA256(key, service)
	return hmacSHA256(key, "aws4_request")
}

func awsEscape(value string) string {
	escaped := url.QueryEscape(value)
	escaped = strings.ReplaceAll(escaped, "+", "%20")
	escaped = strings.ReplaceAll(escaped, "%7E", "~")
	return escaped
}

func canonicalQuery(pairs [][2]string) string {
	encoded := make([][2]string, 0, len(pairs))
	for _, pair := range pairs {
		encoded = append(encoded, [2]string{awsEscape(pair[0]), awsEscape(pair[1])})
	}
	sort.Slice(encoded, func(i, j int) bool {
		if encoded[i][0] == encoded[j][0] {
			return encoded[i][1] < encoded[j][1]
		}
		return encoded[i][0] < encoded[j][0]
	})
	parts := make([]string, 0, len(encoded))
	for _, pair := range encoded {
		parts = append(parts, pair[0]+"="+pair[1])
	}
	return strings.Join(parts, "&")
}

func collapseSpaces(value string) string {
	return strings.Join(strings.Fields(value), " ")
}

func canonicalHeaders(headers map[string]string) (string, string) {
	keys := make([]string, 0, len(headers))
	normalized := make(map[string]string, len(headers))
	for key, value := range headers {
		lower := strings.ToLower(strings.TrimSpace(key))
		normalized[lower] = collapseSpaces(value)
		keys = append(keys, lower)
	}
	sort.Strings(keys)
	var builder strings.Builder
	for _, key := range keys {
		builder.WriteString(key)
		builder.WriteByte(':')
		builder.WriteString(normalized[key])
		builder.WriteByte('\n')
	}
	return builder.String(), strings.Join(keys, ";")
}

func signV4(in sigV4Input) (map[string]string, string) {
	if in.now.IsZero() {
		in.now = time.Now()
	}
	moment := in.now.UTC()
	amzDate := moment.Format("20060102T150405Z")
	dateStamp := moment.Format("20060102")
	if in.region == "" {
		in.region = "auto"
	}
	if in.service == "" {
		in.service = "s3"
	}
	if in.payloadHash == "" {
		in.payloadHash = emptySHA256
	}

	parsed, err := url.Parse(in.rawURL)
	if err != nil {
		return map[string]string{}, ""
	}
	canonicalURI := parsed.EscapedPath()
	if canonicalURI == "" {
		canonicalURI = "/"
	}
	existing := make([][2]string, 0)
	for key, values := range parsed.Query() {
		for _, value := range values {
			existing = append(existing, [2]string{key, value})
		}
	}
	scope := dateStamp + "/" + in.region + "/" + in.service + "/aws4_request"

	if in.presign {
		queryPairs := append([][2]string{}, existing...)
		queryPairs = append(queryPairs,
			[2]string{"X-Amz-Algorithm", "AWS4-HMAC-SHA256"},
			[2]string{"X-Amz-Credential", in.accessKey + "/" + scope},
			[2]string{"X-Amz-Date", amzDate},
			[2]string{"X-Amz-Expires", strconv.Itoa(in.expires)},
			[2]string{"X-Amz-SignedHeaders", ""},
		)
		headersToSign := map[string]string{"host": parsed.Host}
		for key, value := range in.headers {
			headersToSign[key] = value
		}
		canonicalHeaderText, signedHeaders := canonicalHeaders(headersToSign)
		for i := range queryPairs {
			if queryPairs[i][0] == "X-Amz-SignedHeaders" {
				queryPairs[i][1] = signedHeaders
			}
		}
		query := canonicalQuery(queryPairs)
		canonicalRequest := strings.Join([]string{
			strings.ToUpper(in.method),
			canonicalURI,
			query,
			canonicalHeaderText,
			signedHeaders,
			"UNSIGNED-PAYLOAD",
		}, "\n")
		stringToSign := strings.Join([]string{
			"AWS4-HMAC-SHA256",
			amzDate,
			scope,
			sha256Hex(canonicalRequest),
		}, "\n")
		signature := hex.EncodeToString(hmacSHA256(signingKey(in.secretKey, dateStamp, in.region, in.service), stringToSign))
		finalPairs := append(queryPairs, [2]string{"X-Amz-Signature", signature})
		finalURL := parsed.Scheme + "://" + parsed.Host + canonicalURI + "?" + canonicalQuery(finalPairs)
		return nil, finalURL
	}

	headersToSign := map[string]string{
		"host":                 parsed.Host,
		"x-amz-content-sha256": in.payloadHash,
		"x-amz-date":           amzDate,
	}
	for key, value := range in.headers {
		headersToSign[key] = value
	}
	canonicalHeaderText, signedHeaders := canonicalHeaders(headersToSign)
	canonicalRequest := strings.Join([]string{
		strings.ToUpper(in.method),
		canonicalURI,
		canonicalQuery(existing),
		canonicalHeaderText,
		signedHeaders,
		in.payloadHash,
	}, "\n")
	stringToSign := strings.Join([]string{
		"AWS4-HMAC-SHA256",
		amzDate,
		scope,
		sha256Hex(canonicalRequest),
	}, "\n")
	signature := hex.EncodeToString(hmacSHA256(signingKey(in.secretKey, dateStamp, in.region, in.service), stringToSign))
	result := map[string]string{
		"Authorization":        "AWS4-HMAC-SHA256 Credential=" + in.accessKey + "/" + scope + ", SignedHeaders=" + signedHeaders + ", Signature=" + signature,
		"X-Amz-Content-Sha256": in.payloadHash,
		"X-Amz-Date":           amzDate,
	}
	for key, value := range in.headers {
		result[canonicalHeaderName(key)] = value
	}
	return result, ""
}

func canonicalHeaderName(key string) string {
	switch strings.ToLower(key) {
	case "content-type":
		return "Content-Type"
	default:
		return key
	}
}

func sha256Hex(value string) string {
	sum := sha256.Sum256([]byte(value))
	return hex.EncodeToString(sum[:])
}
