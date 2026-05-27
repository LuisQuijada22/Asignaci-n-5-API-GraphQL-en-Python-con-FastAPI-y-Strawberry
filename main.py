
import time
import socket
import subprocess
import platform
import re
import datetime
from typing import Annotated, Union
from fastapi import FastAPI
import strawberry
from strawberry.fastapi import GraphQLRouter
import ping3
import dns.resolver
import dns.exception
# ==========================================
# DEFINICIÓN DE TIPOS DE DATOS GRAPHQL (TYPES)
# ==========================================
@strawberry.type
class PingData:
    """Datos expandidos y detallados devueltos por una operación de ping exitosa."""
    address: str
    min_rtt: float
    avg_rtt: float
    max_rtt: float
    rtts: list[float]
    packets_sent: int
    packets_received: int
    packet_loss: float
    jitter: float
    is_alive: bool
@strawberry.type
class ResolveData:
    """Datos detallados devueltos por una resolución DNS exitosa."""
    hostname: str
    ip: str
    ips: list[str]
    ttl: int
    resolved_at: str
@strawberry.type
class TraceData:
    """Datos detallados devueltos por una operación de traceroute exitosa."""
    address: str
    target_ip: str
    hops: list[str]
    total_hops: int
    is_completed: bool
@strawberry.type
class ErrorResponse:
    """Estructura de respuesta uniforme para reportar errores en las operaciones."""
    success: bool = False
    error_type: str
    message: str
@strawberry.type
class GenericResponse:
    """Estructura base/genérica para las respuestas exitosas de red."""
    function: str
    output_type: str
    message: str
# Extendemos GenericResponse para cada tipo de operación agregando la clave 'data' correspondiente
@strawberry.type
class PingResponse(GenericResponse):
    """Respuesta extendida para la operación de ping."""
    data: PingData
@strawberry.type
class ResolveResponse(GenericResponse):
    """Respuesta extendida para la operación de resolución DNS."""
    data: ResolveData
@strawberry.type
class TraceResponse(GenericResponse):
    """Respuesta extendida para la operación de traceroute."""
    data: TraceData
# ==========================================
# UNIONES DE GRAPHQL PARA MANEJO DE ERRORES
# ==========================================
# Se utiliza la definición moderna de Strawberry con typing.Annotated y typing.Union.
PingResult = Annotated[
    Union[PingResponse, ErrorResponse],
    strawberry.union("PingResult")
]
ResolveResult = Annotated[
    Union[ResolveResponse, ErrorResponse],
    strawberry.union("ResolveResult")
]
TraceResult = Annotated[
    Union[TraceResponse, ErrorResponse],
    strawberry.union("TraceResult")
]
# ==========================================
# TIPOS DE ENTRADA (INPUT TYPES)
# ==========================================
@strawberry.input
class PingInput:
    """Parámetros de entrada para la operación de ping."""
    address: str
    count: int = 4
@strawberry.input
class ResolveInput:
    """Parámetros de entrada para la resolución DNS."""
    hostname: str
@strawberry.input
class TraceInput:
    """Parámetros de entrada para la operación de traceroute."""
    address: str
# ==========================================
# LÓGICA DE NEGOCIO / FUNCIONES AUXILIARES
# ==========================================
def execute_ping(address: str, count: int) -> Union[PingResponse, ErrorResponse]:
    """
    Realiza ping a una dirección IP o dominio.
    Calcula latencias mín/máx/prom, jitter, pérdida de paquetes y estado de conexión.
    """
    # Validación básica de entradas
    if count <= 0:
        return ErrorResponse(
            success=False,
            error_type="ValidationError",
            message="El parámetro 'count' debe ser un número entero mayor que 0."
        )
    if not address or not address.strip():
        return ErrorResponse(
            success=False,
            error_type="ValidationError",
            message="La dirección IP o dominio no puede estar vacía."
        )
    clean_address = address.strip()
    delays = []
    packets_sent = count
    try:
        for _ in range(count):
            try:
                # Realiza el ping y obtiene el tiempo en segundos (timeout 2.0s)
                delay = ping3.ping(clean_address, timeout=2.0)
                
                if delay is None:
                    # Timeout para este paquete individual
                    continue
                elif delay is False:
                    # Indica que el host es desconocido o hay error de red
                    return ErrorResponse(
                        success=False,
                        error_type="HostNotFound",
                        message=f"No se pudo encontrar o resolver el host: {clean_address}"
                    )
                
                # Convertimos de segundos a milisegundos
                delays.append(delay * 1000.0)
                
            except ping3.errors.HostUnknown:
                return ErrorResponse(
                    success=False,
                    error_type="HostNotFound",
                    message=f"Host desconocido o no encontrado: {clean_address}"
                )
            except ping3.errors.PingError as pe:
                return ErrorResponse(
                    success=False,
                    error_type="ConnectionError",
                    message=f"Error de red durante el ping: {str(pe)}"
                )
            except PermissionError:
                return ErrorResponse(
                    success=False,
                    error_type="InsufficientPermissions",
                    message="Permisos insuficientes para realizar ping. En Linux, ping3 requiere permisos de root (sudo) o configurar cap_net_raw."
                )
            except Exception as e:
                err_lower = str(e).lower()
                if "permission" in err_lower or "not permitted" in err_lower:
                    return ErrorResponse(
                        success=False,
                        error_type="InsufficientPermissions",
                        message="Permisos insuficientes para realizar ping. En Linux, ping3 requiere permisos de root (sudo) o configurar cap_net_raw."
                    )
                return ErrorResponse(
                    success=False,
                    error_type="GeneralException",
                    message=f"Error inesperado al hacer ping: {str(e)}"
                )
            
            # Pausa breve entre pings sucesivos
            time.sleep(0.1)
    except PermissionError:
        return ErrorResponse(
            success=False,
            error_type="InsufficientPermissions",
            message="Permisos insuficientes para realizar ping. En Linux, ping3 requiere permisos de root (sudo) o configurar cap_net_raw."
        )
    except Exception as e:
        return ErrorResponse(
            success=False,
            error_type="GeneralException",
            message=f"Error crítico en el proceso de ping: {str(e)}"
        )
    packets_received = len(delays)
    packet_loss = ((packets_sent - packets_received) / packets_sent) * 100.0
    # Lógica de cálculo matemático de métricas
    if packets_received > 0:
        is_alive = True
        min_rtt = min(delays)
        max_rtt = max(delays)
        avg_rtt = sum(delays) / packets_received
        
        # Jitter: promedio de diferencias absolutas de RTTs consecutivos
        if packets_received > 1:
            diffs = [abs(delays[i] - delays[i - 1]) for i in range(1, len(delays))]
            jitter = sum(diffs) / len(diffs)
        else:
            jitter = 0.0
    else:
        is_alive = False
        min_rtt = 0.0
        max_rtt = 0.0
        avg_rtt = 0.0
        jitter = 0.0
    return PingResponse(
        function="ping",
        output_type="Host",
        message="Ping completado exitosamente",
        data=PingData(
            address=clean_address,
            min_rtt=round(min_rtt, 2),
            avg_rtt=round(avg_rtt, 2),
            max_rtt=round(max_rtt, 2),
            rtts=[round(r, 2) for r in delays],
            packets_sent=packets_sent,
            packets_received=packets_received,
            packet_loss=round(packet_loss, 2),
            jitter=round(jitter, 2),
            is_alive=is_alive
        )
    )
def execute_resolve(hostname: str) -> Union[ResolveResponse, ErrorResponse]:
    """
    Resuelve un dominio (hostname) a sus direcciones IP usando dnspython con fallback a socket.
    Obtiene todas las IPs, el TTL y la hora exacta de la consulta.
    """
    if not hostname or not hostname.strip():
        return ErrorResponse(
            success=False,
            error_type="ValidationError",
            message="El nombre de host no puede estar vacío."
        )
    clean_hostname = hostname.strip()
    # Validación para evitar esquemas URL comunes
    if "://" in clean_hostname:
        return ErrorResponse(
            success=False,
            error_type="InvalidDNS",
            message=f"Nombre de host inválido: '{hostname}'. No incluya el protocolo (e.g. http:// o https://)."
        )
    resolved_at = datetime.datetime.now().isoformat()
    try:
        # Intenta resolver usando dnspython (Registro A)
        resolver = dns.resolver.Resolver()
        resolver.timeout = 3.0
        resolver.lifetime = 3.0
        
        answers = resolver.resolve(clean_hostname, 'A')
        
        if not answers:
            return ErrorResponse(
                success=False,
                error_type="HostNotFound",
                message=f"No se encontraron registros de tipo A para: {clean_hostname}"
            )
            
        ips = [str(rdata) for rdata in answers]
        primary_ip = ips[0]
        ttl = answers.ttl
        
        return ResolveResponse(
            function="resolve",
            output_type="Host",
            message="Nombre de host resuelto con éxito",
            data=ResolveData(
                hostname=clean_hostname,
                ip=primary_ip,
                ips=ips,
                ttl=int(ttl),
                resolved_at=resolved_at
            )
        )
    except dns.resolver.NXDOMAIN:
        return ErrorResponse(
            success=False,
            error_type="HostNotFound",
            message=f"Host no encontrado: El dominio '{clean_hostname}' no existe."
        )
    except dns.resolver.NoAnswer:
        return ErrorResponse(
            success=False,
            error_type="HostNotFound",
            message=f"El servidor DNS respondió pero no contiene dirección IP para '{clean_hostname}'."
        )
    except dns.resolver.NoNameservers:
        return ErrorResponse(
            success=False,
            error_type="ConnectionError",
            message="Error de red: No se pudo contactar con ningún servidor DNS."
        )
    except dns.exception.Timeout:
        return ErrorResponse(
            success=False,
            error_type="TimeoutExceeded",
            message="El servidor de nombres de DNS tardó demasiado en responder (Tiempo de espera agotado)."
        )
    except dns.exception.DNSException as dns_err:
        return ErrorResponse(
            success=False,
            error_type="InvalidDNS",
            message=f"Excepción DNS específica: {str(dns_err)}"
        )
    except Exception as e:
        # Fallback a la librería interna 'socket' del sistema
        try:
            primary_ip = socket.gethostbyname(clean_hostname)
            return ResolveResponse(
                function="resolve",
                output_type="Host",
                message="Nombre de host resuelto con éxito usando socket como respaldo",
                data=ResolveData(
                    hostname=clean_hostname,
                    ip=primary_ip,
                    ips=[primary_ip],
                    ttl=300, # Valor de caché TTL por defecto
                    resolved_at=resolved_at
                )
            )
        except socket.gaierror as gai_err:
            return ErrorResponse(
                success=False,
                error_type="HostNotFound",
                message=f"No se pudo resolver el dominio '{clean_hostname}'. Error de socket: {str(gai_err)}"
            )
        except Exception as ex:
            return ErrorResponse(
                success=False,
                error_type="GeneralException",
                message=f"Error inesperado al resolver host: {str(ex)}"
            )
def execute_traceroute(address: str) -> Union[TraceResponse, ErrorResponse]:
    """
    Obtiene la ruta de red utilizando el comando traceroute de Linux/Unix
    (o tracert en Windows si se ejecuta en local).
    Extrae la IP destino, los saltos, y si llegó con éxito.
    """
    if not address or not address.strip():
        return ErrorResponse(
            success=False,
            error_type="ValidationError",
            message="La dirección IP o nombre de host no puede estar vacía."
        )
    clean_address = address.strip()
    # Sanitización estricta de la dirección para prevenir inyección de comandos
    if not re.match(r"^[a-zA-Z0-9\.\-]+$", clean_address):
        return ErrorResponse(
            success=False,
            error_type="ValidationError",
            message="Dirección inválida. Solo se permiten caracteres alfanuméricos, puntos y guiones."
        )
    system_os = platform.system().lower()
    
    # Configurar el comando adecuado dependiendo del sistema operativo
    if "windows" in system_os:
        # -d: No resuelve IPs a nombres para ir rápido
        # -h 20: Máximo 20 saltos
        cmd = ["tracert", "-d", "-h", "20", clean_address]
    else:
        # -n: No resuelve IPs a nombres
        # -m 20: Máximo 20 saltos
        # -q 1: Un solo paquete por salto
        cmd = ["traceroute", "-n", "-m", "20", "-q", "1", clean_address]
    try:
        # Ejecuta el comando de traceroute de forma segura (sin shell=True)
        result = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=45.0  # Timeout total de 45 segundos
        )
        # Si el comando retorna error o no se encuentra instalado
        if result.returncode != 0:
            err_msg = result.stderr.strip()
            # Si el ejecutable no está disponible en la terminal de Linux
            if "not found" in err_msg or "no se encontró" in err_msg or "no tal archivo" in err_msg:
                return ErrorResponse(
                    success=False,
                    error_type="TracerouteNotInstalled",
                    message="El binario 'traceroute' no está instalado en este sistema Ubuntu. Instálelo con 'sudo apt install traceroute'."
                )
            return ErrorResponse(
                success=False,
                error_type="ConnectionError",
                message=f"Error en la ejecución de traceroute: {err_msg}"
            )
        stdout_str = result.stdout.strip()
        lines = stdout_str.split("\n")
        
        if not lines or len(lines) == 0:
            return ErrorResponse(
                success=False,
                error_type="EmptyDataDivision",
                message="El comando traceroute no arrojó ninguna salida."
            )
        # Extraer la IP destino del encabezado usando regex (por ejemplo: "... (1.1.1.1) ...")
        target_ip = ""
        header_line = lines[0]
        ip_match = re.search(r"\(([0-9a-fA-F\.\:]+)\)", header_line)
        if ip_match:
            target_ip = ip_match.group(1)
        else:
            # Fallback para resolverla de forma DNS local
            try:
                target_ip = socket.gethostbyname(clean_address)
            except Exception:
                pass
        # Parsear los saltos obtenidos de la salida estándar (saltando el encabezado)
        hops = []
        for line in lines[1:]:
            cleaned_line = line.strip()
            if cleaned_line:
                hops.append(cleaned_line)
        if not hops:
            return ErrorResponse(
                success=False,
                error_type="EmptyDataDivision",
                message="El comando traceroute no arrojó ningún salto de red."
            )
        # Determinar si el traceroute fue completado con éxito
        is_completed = False
        if target_ip:
            # Verificamos si el último salto contiene la IP destino
            last_hop = hops[-1]
            if target_ip in last_hop:
                is_completed = True
        else:
            # Fallback si no hay IP destino pero el último salto respondió sin asteriscos
            if "*" not in hops[-1]:
                is_completed = True
        return TraceResponse(
            function="traceroute",
            output_type="Hops",
            message="Traceroute finalizado exitosamente",
            data=TraceData(
                address=clean_address,
                target_ip=target_ip,
                hops=hops,
                total_hops=len(hops),
                is_completed=is_completed
            )
        )
    except FileNotFoundError:
        return ErrorResponse(
            success=False,
            error_type="TracerouteNotInstalled",
            message="El comando 'traceroute' no está instalado o no se encuentra en el PATH del sistema Ubuntu. Instálelo con 'sudo apt-get install traceroute'."
        )
    except subprocess.TimeoutExpired:
        return ErrorResponse(
            success=False,
            error_type="TimeoutExceeded",
            message="El comando traceroute superó el tiempo de espera máximo permitido (45s)."
        )
    except PermissionError:
        return ErrorResponse(
            success=False,
            error_type="InsufficientPermissions",
            message="Permisos denegados para ejecutar el comando de traceroute."
        )
    except Exception as e:
        return ErrorResponse(
            success=False,
            error_type="GeneralException",
            message=f"Error general en la ejecución de traceroute: {str(e)}"
        )
# ==========================================
# CONFIGURACIÓN DE GRAPHQL EN FASTAPI
# ==========================================
@strawberry.type
class Query:
    @strawberry.field(description="Realiza un ping a una dirección IP o dominio configurado.")
    def ping(self, datos: PingInput) -> PingResult:
        return execute_ping(datos.address, datos.count)
    @strawberry.field(description="Obtiene la ruta de red (traceroute) hacia el destino.")
    def traceroute(self, datos: TraceInput) -> TraceResult:
        return execute_traceroute(datos.address)
    @strawberry.field(description="Resuelve una dirección DNS a su correspondiente IP.")
    def resolve(self, datos: ResolveInput) -> ResolveResult:
        return execute_resolve(datos.hostname)
# Crear esquema y enrutador GraphQL de Strawberry
schema = strawberry.Schema(query=Query)
graphql_app = GraphQLRouter(schema)
# Inicializar aplicación FastAPI e incluir la ruta GraphQL
app = FastAPI(
    title="Network Analysis API",
    description="API de GraphQL para análisis de red en Ubuntu con FastAPI, Strawberry, ping3, dnspython y traceroute.",
    version="1.0.0"
)
app.include_router(graphql_app, prefix="/graphql")
# Ruta raíz para redirección rápida o estado de salud
@app.get("/")
def read_root():
    return {
        "status": "online",
        "graphql_playground": "/graphql",
        "message": "API de Análisis de Red activa. Accede a /graphql para realizar consultas."
    }
