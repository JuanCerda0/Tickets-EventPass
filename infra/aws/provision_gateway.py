#!/usr/bin/env python3
"""Provisiona API Gateway HTTP -> VPC Link -> ALB interno -> Swarm."""

import argparse
import base64
import json
import os
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

from configure_tickets_lambda import MANAGER_ID, REGION, aws


WORKER_ID = "i-05a648ebb1c29fff9"
ALB_NAME = "eventpass-gateway-alb"
LINK_NAME = "eventpass-gateway-vpc-link"
API_NAME = "eventpass-http-api"
AUTH_NAME = "eventpass-gateway-jwt"
SERVICES = {
    "users": (8080, ["/api/v1/auth/*", "/api/v1/usuarios", "/api/v1/usuarios/*"]),
    "tickets": (8081, ["/api/v1/tickets", "/api/v1/tickets/*"]),
    "ordenes": (8083, ["/api/v1/ordenes", "/api/v1/ordenes/*"]),
    "eventos": (8084, ["/api/v1/eventos", "/api/v1/eventos/*"]),
}
PUBLIC_ROUTES = [
    "POST /api/v1/usuarios", "POST /api/v1/auth/login",
    "GET /api/v1/eventos", "GET /api/v1/eventos/{eventoId}",
]
PROTECTED_ROUTES = [
    "GET /api/v1/usuarios/me", "PATCH /api/v1/usuarios/me", "DELETE /api/v1/usuarios/me",
    "POST /api/v1/ordenes", "GET /api/v1/ordenes/{ordenId}",
    "GET /api/v1/tickets/mis-tickets", "POST /api/v1/tickets/{codigo}/validaciones",
]


def ensure_group(vpc, name):
    groups = aws("ec2", "describe-security-groups", "--filters",
                 f"Name=vpc-id,Values={vpc}", f"Name=group-name,Values={name}")["SecurityGroups"]
    if groups:
        return groups[0]["GroupId"]
    return aws("ec2", "create-security-group", "--group-name", name,
               "--description", "EventPass private API Gateway integration",
               "--vpc-id", vpc)["GroupId"]


def allow_from_group(group, port, source):
    rules = aws("ec2", "describe-security-groups", "--group-ids", group)["SecurityGroups"][0]["IpPermissions"]
    if any(rule.get("IpProtocol") == "tcp" and rule.get("FromPort") == port
           and rule.get("ToPort") == port
           and any(pair.get("GroupId") == source for pair in rule.get("UserIdGroupPairs", []))
           for rule in rules):
        return
    aws("ec2", "authorize-security-group-ingress", "--group-id", group,
        "--ip-permissions", json.dumps([{"IpProtocol": "tcp", "FromPort": port,
                                         "ToPort": port, "UserIdGroupPairs": [{"GroupId": source}]}]))


def find_alb():
    try:
        return aws("elbv2", "describe-load-balancers", "--names", ALB_NAME)["LoadBalancers"][0]
    except RuntimeError as exc:
        if "LoadBalancerNotFound" not in str(exc):
            raise
        return None


def ensure_alb(vpc, subnets, link_group, backend_group, targets):
    alb_group = ensure_group(vpc, "eventpass-gateway-alb-sg")
    allow_from_group(alb_group, 80, link_group)
    for port, _ in SERVICES.values():
        allow_from_group(backend_group, port, alb_group)
    alb = find_alb()
    if not alb:
        alb = aws("elbv2", "create-load-balancer", "--name", ALB_NAME,
                  "--type", "application", "--scheme", "internal",
                  "--security-groups", alb_group, "--subnets", *subnets)["LoadBalancers"][0]
    if alb["Scheme"] != "internal" or alb["VpcId"] != vpc:
        raise RuntimeError("El ALB existente no es privado o pertenece a otra VPC")
    alb_arn = alb["LoadBalancerArn"]
    groups = {g["TargetGroupName"]: g for g in
              aws("elbv2", "describe-target-groups")["TargetGroups"]}
    targets_by_service = {}
    for name, (port, _) in SERVICES.items():
        tg_name = f"eventpass-gw-{name}"
        if tg_name not in groups:
            groups[tg_name] = aws("elbv2", "create-target-group", "--name", tg_name,
                                  "--protocol", "HTTP", "--port", str(port),
                                  "--target-type", "ip", "--vpc-id", vpc,
                                  "--health-check-path", "/actuator/health",
                                  "--matcher", json.dumps({"HttpCode": "200,401"}),
                                  "--healthy-threshold-count", "2")["TargetGroups"][0]
        elif (groups[tg_name]["Matcher"]["HttpCode"] != "200,401"
              or groups[tg_name]["HealthyThresholdCount"] != 2):
            aws("elbv2", "modify-target-group", "--target-group-arn", groups[tg_name]["TargetGroupArn"],
                "--matcher", json.dumps({"HttpCode": "200,401"}),
                "--healthy-threshold-count", "2")
        tg_arn = groups[tg_name]["TargetGroupArn"]
        desired = [{"Id": address, "Port": port} for address in targets]
        aws("elbv2", "register-targets", "--target-group-arn", tg_arn,
            "--targets", json.dumps(desired))
        targets_by_service[name] = tg_arn
    listeners = aws("elbv2", "describe-listeners", "--load-balancer-arn", alb_arn)["Listeners"]
    if listeners:
        listener_arn = listeners[0]["ListenerArn"]
    else:
        listener_arn = aws("elbv2", "create-listener", "--load-balancer-arn", alb_arn,
                           "--protocol", "HTTP", "--port", "80", "--default-actions",
                           "Type=fixed-response,FixedResponseConfig={StatusCode=403,ContentType=text/plain,MessageBody=Forbidden}")["Listeners"][0]["ListenerArn"]
    rules = aws("elbv2", "describe-rules", "--listener-arn", listener_arn)["Rules"]
    priorities = {r["Priority"] for r in rules}
    for priority, (name, (_, patterns)) in enumerate(SERVICES.items(), start=10):
        if str(priority) in priorities:
            continue
        aws("elbv2", "create-rule", "--listener-arn", listener_arn,
            "--priority", str(priority), "--conditions",
            json.dumps([{"Field": "path-pattern", "PathPatternConfig": {"Values": patterns}}]),
            "--actions", f"Type=forward,TargetGroupArn={targets_by_service[name]}")
    return listener_arn, targets_by_service


def users_secret():
    configured = os.environ.get("JWT_SECRET_BASE64", "").strip()
    if configured:
        if len(base64.b64decode(configured, validate=True)) < 32:
            raise RuntimeError("JWT_SECRET_BASE64 debe decodificar al menos 32 bytes")
        return configured
    env_path = Path(__file__).resolve().parents[3] / "Users-EventPass" / ".env"
    if not env_path.exists():
        raise RuntimeError("Falta JWT_SECRET_BASE64 en Actions o en el .env local de Users")
    for line in env_path.read_text(encoding="utf-8-sig").splitlines():
        if line.startswith("JWT_SECRET_BASE64="):
            value = line.partition("=")[2].strip().strip('"')
            if len(base64.b64decode(value, validate=True)) >= 32:
                return value
    raise RuntimeError("Falta JWT_SECRET_BASE64 en el .env local de Users")


def ensure_authorizer_function(account):
    name = AUTH_NAME
    code = Path(__file__).with_name("gateway_authorizer.py")
    with tempfile.TemporaryDirectory() as temp:
        zip_path = Path(temp) / "authorizer.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as package:
            package.write(code, "gateway_authorizer.py")
        try:
            config = aws("lambda", "get-function-configuration", "--function-name", name)
        except RuntimeError as exc:
            if "ResourceNotFoundException" not in str(exc):
                raise
            config = None
        if config:
            aws("lambda", "update-function-code", "--function-name", name,
                "--zip-file", f"fileb://{zip_path}")
            subprocess.run(["aws", "lambda", "wait", "function-updated", "--function-name", name,
                            "--region", REGION], check=True)
            aws("lambda", "update-function-configuration", "--function-name", name,
                "--environment", json.dumps({"Variables": {"JWT_SECRET_BASE64": users_secret()}}))
        else:
            aws("lambda", "create-function", "--function-name", name,
                "--runtime", "python3.12", "--handler", "gateway_authorizer.handler",
                "--role", f"arn:aws:iam::{account}:role/LabRole", "--timeout", "5",
                "--zip-file", f"fileb://{zip_path}",
                "--environment", json.dumps({"Variables": {"JWT_SECRET_BASE64": users_secret()}}))
    subprocess.run(["aws", "lambda", "wait", "function-updated", "--function-name", name,
                    "--region", REGION], check=True)
    return f"arn:aws:lambda:{REGION}:{account}:function:{name}"


def ensure_gateway(listener_arn, link_id, authorizer_arn, account):
    apis = aws("apigatewayv2", "get-apis")["Items"]
    api = next((item for item in apis if item["Name"] == API_NAME), None)
    if not api:
        api = aws("apigatewayv2", "create-api", "--name", API_NAME,
                  "--protocol-type", "HTTP")
    api_id = api["ApiId"]
    integrations = aws("apigatewayv2", "get-integrations", "--api-id", api_id)["Items"]
    integration = next((item for item in integrations if item.get("IntegrationUri") == listener_arn), None)
    if not integration:
        integration = aws("apigatewayv2", "create-integration", "--api-id", api_id,
                          "--integration-type", "HTTP_PROXY", "--connection-type", "VPC_LINK",
                          "--connection-id", link_id, "--integration-uri", listener_arn,
                          "--integration-method", "ANY", "--payload-format-version", "1.0",
                          "--request-parameters", "overwrite:path=$request.path")
    auths = aws("apigatewayv2", "get-authorizers", "--api-id", api_id)["Items"]
    auth = next((item for item in auths if item["Name"] == AUTH_NAME), None)
    if not auth:
        auth = aws("apigatewayv2", "create-authorizer", "--api-id", api_id,
                   "--name", AUTH_NAME, "--authorizer-type", "REQUEST",
                   "--authorizer-uri", f"arn:aws:apigateway:{REGION}:lambda:path/2015-03-31/functions/{authorizer_arn}/invocations",
                   "--authorizer-payload-format-version", "2.0", "--enable-simple-responses",
                   "--authorizer-result-ttl-in-seconds", "0",
                   "--identity-source", "$request.header.Authorization")
    try:
        aws("lambda", "add-permission", "--function-name", AUTH_NAME,
            "--statement-id", "EventPassGatewayAuthorizer", "--action", "lambda:InvokeFunction",
            "--principal", "apigateway.amazonaws.com", "--source-arn",
            f"arn:aws:execute-api:{REGION}:{account}:{api_id}/authorizers/{auth['AuthorizerId']}")
    except RuntimeError as exc:
        if "ResourceConflictException" not in str(exc):
            raise
    routes = {item["RouteKey"] for item in aws("apigatewayv2", "get-routes", "--api-id", api_id)["Items"]}
    for route in PUBLIC_ROUTES + PROTECTED_ROUTES:
        if route in routes:
            continue
        args = ["apigatewayv2", "create-route", "--api-id", api_id, "--route-key", route,
                "--target", f"integrations/{integration['IntegrationId']}"]
        if route in PROTECTED_ROUTES:
            args.extend(["--authorization-type", "CUSTOM", "--authorizer-id", auth["AuthorizerId"]])
        aws(*args)
    stages = {item["StageName"] for item in aws("apigatewayv2", "get-stages", "--api-id", api_id)["Items"]}
    if "$default" not in stages:
        aws("apigatewayv2", "create-stage", "--api-id", api_id,
            "--stage-name", "$default", "--auto-deploy")
    return api["ApiEndpoint"]


def wait_ready(link_id, target_groups):
    for _ in range(40):
        links = aws("apigatewayv2", "get-vpc-links")["Items"]
        link = next(item for item in links if item["VpcLinkId"] == link_id)
        if link["VpcLinkStatus"] == "FAILED":
            raise RuntimeError("VPC Link falló durante la inicialización")
        states = {}
        for name, arn in target_groups.items():
            result = aws("elbv2", "describe-target-health", "--target-group-arn", arn)
            states[name] = [item["TargetHealth"]["State"] for item in result["TargetHealthDescriptions"]]
        if link["VpcLinkStatus"] == "AVAILABLE" and all(
                len(targets) == 2 and all(state == "healthy" for state in targets)
                for targets in states.values()):
            return
        time.sleep(15)
    raise RuntimeError("VPC Link o los cuatro servicios no alcanzaron estado saludable")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock-down", action="store_true",
                        help="retira acceso directo público a 8080/8081 después de probar el Gateway")
    args = parser.parse_args()
    account = aws("sts", "get-caller-identity")["Account"]
    instances = aws("ec2", "describe-instances", "--instance-ids", MANAGER_ID, WORKER_ID)
    nodes = [instance for reservation in instances["Reservations"] for instance in reservation["Instances"]]
    if len(nodes) != 2 or any(node["State"]["Name"] != "running" for node in nodes):
        raise RuntimeError("Manager y worker deben estar encendidos")
    manager = next(node for node in nodes if node["InstanceId"] == MANAGER_ID)
    vpc = manager["VpcId"]
    backend_group = manager["SecurityGroups"][0]["GroupId"]
    if args.lock_down:
        permissions = aws("ec2", "describe-security-groups", "--group-ids", backend_group)["SecurityGroups"][0]["IpPermissions"]
        for rule in permissions:
            if rule.get("IpProtocol") == "tcp" and rule.get("FromPort") == rule.get("ToPort") and rule.get("FromPort") in (8080, 8081):
                if rule.get("IpRanges"):
                    aws("ec2", "revoke-security-group-ingress", "--group-id", backend_group,
                        "--ip-permissions", json.dumps([{"IpProtocol": "tcp",
                            "FromPort": rule["FromPort"], "ToPort": rule["ToPort"],
                            "IpRanges": rule["IpRanges"]}]))
                    print(f"Retirado acceso CIDR directo a {rule['FromPort']}")
        return
    subnets = aws("ec2", "describe-subnets", "--filters", f"Name=vpc-id,Values={vpc}")["Subnets"]
    subnet_ids = [next(item["SubnetId"] for item in subnets if item["AvailabilityZone"] == az)
                  for az in ("us-east-1a", "us-east-1b")]
    link_group = ensure_group(vpc, "eventpass-gateway-link-sg")
    listener, target_groups = ensure_alb(vpc, subnet_ids, link_group, backend_group,
                                         [node["PrivateIpAddress"] for node in nodes])
    links = aws("apigatewayv2", "get-vpc-links")["Items"]
    link = next((item for item in links if item["Name"] == LINK_NAME), None)
    if not link:
        link = aws("apigatewayv2", "create-vpc-link", "--name", LINK_NAME,
                   "--subnet-ids", *subnet_ids, "--security-group-ids", link_group)
    auth_arn = ensure_authorizer_function(account)
    endpoint = ensure_gateway(listener, link["VpcLinkId"], auth_arn, account)
    wait_ready(link["VpcLinkId"], target_groups)
    print(f"API Gateway: {endpoint}")
    print(f"VPC Link: AVAILABLE; ALB: {ALB_NAME}")
    for name, target_group in target_groups.items():
        status = aws("elbv2", "describe-target-health", "--target-group-arn", target_group)
        print(f"{name}: " + ", ".join(item["TargetHealth"]["State"] for item in status["TargetHealthDescriptions"]))


if __name__ == "__main__":
    main()
